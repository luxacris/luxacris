# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""scripts/build_release.py (docs/dev/release.md): the release's files from a clean commit, the same files
from the same commit (the installer aside), the checksums, the notes from the CHANGELOG, the extension zip
without a key, the zips of the kept sources, and the refusals. Each build runs in a scratch repository; the
installer and the shader pack are stand-ins (their own tests: test_installer_build.py, test_shader_pack.py)."""
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import time
import zipfile

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
try:
    import bootstrap
    import build_release as br
finally:
    sys.path.remove(str(ROOT / 'scripts'))
from luxacris import release_check

VERSION = '1.2.3'
TAG = b'SPDX-' + b'License-Identifier: '      # split, so REUSE reads no tag here
# A stand-in for installer/offer-sources.json, for the versions the build pins, and its one kept file.
OFFER_FILE, OFFER_BYTES = 'qtbase-everywhere-src-0.tar.xz', b'the source'
OFFER_MANIFEST = {'versions': br.pinned_versions(),
                  'files': {OFFER_FILE: {'part': 'Qt', 'url': 'https://download.qt.io/x', 'size': len(OFFER_BYTES),
                                         'sha256': hashlib.sha256(OFFER_BYTES).hexdigest(),
                                         'shipped': ['PySide6/Qt6Core.dll', 'PySide6/plugins/platforms/*.dll']}},
                  'not_offered': {'PySide6/opengl32sw.dll': 'MIT'}}
# The Qt and PySide6 files of the frozen bundle of 2026-10-20 (_internal/PySide6 and _internal/shiboken6), but the
# translations' languages and the files left out since (Qt PDF, software OpenGL: build_installer.left_out): what
# installer/offer-sources.json must cover.
FROZEN_2026_10_20 = [
    *(f'PySide6/{n}' for n in ('MSVCP140.dll', 'MSVCP140_1.dll', 'MSVCP140_2.dll', 'Qt6Core.dll', 'Qt6Gui.dll',
                               'Qt6Network.dll', 'Qt6Svg.dll', 'Qt6Widgets.dll', 'QtCore.pyd',
                               'QtGui.pyd', 'QtNetwork.pyd', 'QtSvg.pyd', 'QtWidgets.pyd', 'VCRUNTIME140.dll',
                               'VCRUNTIME140_1.dll', 'pyside6.abi3.dll')),
    *(f'PySide6/plugins/{n}' for n in (
        'generic/qtuiotouchplugin.dll', 'iconengines/qsvgicon.dll', 'imageformats/qgif.dll', 'imageformats/qicns.dll',
        'imageformats/qico.dll', 'imageformats/qjpeg.dll', 'imageformats/qsvg.dll',
        'imageformats/qtga.dll', 'imageformats/qtiff.dll', 'imageformats/qwbmp.dll', 'imageformats/qwebp.dll',
        'networkinformation/qnetworklistmanager.dll', 'platforms/qdirect2d.dll', 'platforms/qminimal.dll',
        'platforms/qoffscreen.dll', 'platforms/qwindows.dll', 'styles/qmodernwindowsstyle.dll',
        'tls/qcertonlybackend.dll', 'tls/qopensslbackend.dll', 'tls/qschannelbackend.dll')),
    'PySide6/translations/qt_de.qm', 'PySide6/translations/qt_help_de.qm', 'PySide6/translations/qtbase_de.qm',
    *(f'shiboken6/{n}' for n in ('MSVCP140.dll', 'Shiboken.pyd', 'VCRUNTIME140.dll', 'VCRUNTIME140_1.dll',
                                 'shiboken6.abi3.dll'))]
# A stand-in for the mpv build's corresponding-source.txt, and its one source file in the runtime archive.
MPV_FILE, MPV_BYTES = 'mingw-w64-libass-0.17.4-1.src.tar.zst', b'libass source'
MPV_CORRESPONDING = f'{hashlib.sha256(MPV_BYTES).hexdigest()}  {MPV_FILE}  https://repo.msys2.org/mingw/sources/{MPV_FILE}\n'
CHANGELOG = f'# Changelog\n\n## {VERSION} (2026-11-01)\n\nThe first release.\n\n- Plays files.\n\n## 1.2.2\n\nOlder.\n'


@pytest.fixture(autouse=True)
def own_git_config(monkeypatch):
    """git here (the tests' and build_release's) reads no user or system configuration: no signing,
    hooks, templates or credential helpers of the developer's run in these repositories."""
    monkeypatch.setenv('GIT_CONFIG_GLOBAL', os.devnull)
    monkeypatch.setenv('GIT_CONFIG_NOSYSTEM', '1')


def _git(repo, *args, text=False):
    return subprocess.run(['git', '-C', str(repo), *args], check=True, capture_output=True, text=text).stdout


def _commit(repo, message='one', *, amend=False):
    _git(repo, 'add', '-A')
    _git(repo, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', *(['--amend'] if amend else []), '-q', '-m', message)
    return _git(repo, 'rev-parse', 'HEAD', text=True).strip()


def _pe(signed=False, bits=32):
    """A minimal Windows program's headers: its security directory empty or not."""
    head = bytearray(1024)
    head[:2] = b'MZ'
    struct.pack_into('<I', head, 0x3C, 0x80)
    head[0x80:0x84] = b'PE\0\0'
    optional = 0x80 + 24
    struct.pack_into('<H', head, optional, 0x10B if bits == 32 else 0x20B)
    directories = optional + (96 if bits == 32 else 112)
    struct.pack_into('<II', head, directories + 32, 0x400 if signed else 0, 0x200 if signed else 0)
    return bytes(head)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A scratch checkout with what a release reads, committed; the shader pack a stand-in zip."""
    repo = tmp_path / 'repo'
    repo.mkdir()
    _git(repo, 'init', '-q', '-b', 'main')
    _git(repo, 'config', 'core.autocrlf', 'true')        # a Windows checkout: the files keep the committed LF
    files = {
        'installer/firefox-releases.json': '[]\n',
        'pyproject.toml': f'[project]\nname = "luxacris"\nversion = "{VERSION}"\n',
        'CHANGELOG.md': CHANGELOG,
        'edge-extension/manifest.json': json.dumps({'manifest_version': 3, 'version': VERSION}),
        'edge-extension/background.js': '// ' + (TAG + b'GPL-3.0-or-later').decode() + '\nconsole.log(1);\n',
        'edge-extension/icons/app-16.png': '\x89PNG',
        'installer/extension-readme.txt': 'The extension, version $version.\nLoad unpacked.\n',
        'LICENSES/GPL-3.0-or-later.txt': 'GPL 3 or later\n',
        'LICENSES/GPL-3.0-only.txt': 'GPL 3\n',
        'LICENSES/Apache-2.0.txt': 'Apache 2\n',
        'LICENSES/CC-BY-4.0.txt': 'CC BY 4\n',
        'LICENSES/LicenseRef-LuxAcris-Logo.txt': 'Logo\n',
        'NOTICE': 'Notice\n',
        '.gitignore': '/dist/\n',
        br.OFFER_SOURCES: json.dumps(OFFER_MANIFEST),
        br.MPV_CORRESPONDING: MPV_CORRESPONDING,
        br.MPV_PINS: _pins(MPV_CORRESPONDING),
    }
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_bytes(text.encode('utf-8'))
    _commit(repo)

    def pack(where, out, version):
        assert (Path(where) / 'CHANGELOG.md').is_file()     # the tree being released
        z = Path(out) / f'LuxAcris-Shader-Pack-{version}.zip'
        with zipfile.ZipFile(z, 'w') as archive:
            archive.writestr(zipfile.ZipInfo('pack/README.md', (1980, 1, 1, 0, 0, 0)), 'pack')
        return z
    monkeypatch.setattr(br, 'shader_pack', pack)
    # the player's mpv build is not in this tree: its archive stands in (test_the_mpv_build_is_packed_as_shipped)
    monkeypatch.setattr(br, 'mpv_build_zip', lambda out, version, root=None: Path(out).write_bytes(b'PK mpv build'))
    store = tmp_path / 'offer-sources'
    store.mkdir()
    (store / OFFER_FILE).write_bytes(OFFER_BYTES)
    monkeypatch.setenv('LUXACRIS_SOURCE_OFFER', str(store))
    kept = tmp_path / 'runtime-archive' / 'mpv-patched' / br.bi.MPV_RELEASE / 'source'
    kept.mkdir(parents=True)
    (kept / MPV_FILE).write_bytes(MPV_BYTES)
    monkeypatch.setenv('LUXACRIS_RUNTIME_ARCHIVE', str(tmp_path / 'runtime-archive'))
    return repo


def _pins(record):
    """installer/mpv-patches/SHA256SUMS as the build pins its corresponding-source.txt (`record`)."""
    return f'{hashlib.sha256(record.encode()).hexdigest()}  corresponding-source.txt\n'


def _more_sources(repo, mpv=None, offer=None):
    """Sources beside the fixture's one of each, kept, recorded and committed: {name: bytes} of the mpv build's
    (its record and the record's pin), and of the offer's (its manifest)."""
    record = MPV_CORRESPONDING + ''.join(f'{hashlib.sha256(data).hexdigest()}  {name}  https://example.invalid/{name}\n'
                                         for name, data in (mpv or {}).items())
    (repo / br.MPV_CORRESPONDING).write_text(record)
    (repo / br.MPV_PINS).write_text(_pins(record))
    for name, data in (mpv or {}).items():
        (br.mpv_source_folder() / name).write_bytes(data)
    store = Path(os.environ['LUXACRIS_SOURCE_OFFER'])
    files = {name: {'part': 'Qt', 'url': 'https://download.qt.io/x', 'size': len(data),
                    'sha256': hashlib.sha256(data).hexdigest(), 'shipped': []} for name, data in (offer or {}).items()}
    (repo / br.OFFER_SOURCES).write_text(json.dumps({**OFFER_MANIFEST, 'files': {**OFFER_MANIFEST['files'], **files}}))
    for name, data in (offer or {}).items():
        (store / name).write_bytes(data)
    _commit(repo, 'more sources', amend=True)


def _built_installer(repo, commit, signed=False, source=None):
    """dist/ as scripts/build_installer.py leaves it: the bundle's build-info.json and source zip, then
    the installer and its checksum."""
    bundle = repo / 'dist' / 'bundle' / 'LuxAcris'
    (bundle / 'Source').mkdir(parents=True)
    if source is None:
        br.bi.write_source_archive(bundle / br.bi.SOURCE_ARCHIVE, repo, commit)
    else:
        (bundle / br.bi.SOURCE_ARCHIVE).write_bytes(source)
    (bundle / 'build-info.json').write_text(json.dumps({'version': VERSION, 'source_commit': commit,
                                                        'source_offer_unfilled': []}))
    setup = repo / 'dist' / f'LuxAcris-Setup-{VERSION}-x64.exe'
    setup.write_bytes(_pe(signed))
    setup.with_suffix('.exe.sha256').write_text(f'{br.sha256(setup)}  {setup.name}\n')
    return setup


def _files(folder):
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in sorted(folder.rglob('*')) if p.is_file()}


def test_the_names_and_the_page():
    assert br.asset_names('1.0.0') == {'installer': 'LuxAcris-Setup-1.0.0-x64.exe',
                                       'extension': 'LuxAcris-Extension-1.0.0.zip',
                                       'firefox': 'LuxAcris-Firefox-1.0.0.xpi',
                                       'updates': 'firefox-updates.json',
                                       'shader_pack': 'LuxAcris-Shader-Pack-1.0.0.zip',
                                       'source': 'LuxAcris-Source-1.0.0.zip',
                                       'mpv': f'LuxAcris-mpv-{br.bi.MPV_RELEASE}.zip',
                                       'mpv_source': f'LuxAcris-mpv-{br.bi.MPV_RELEASE}-Source.zip',
                                       'offer_source': 'LuxAcris-Qt-PyInstaller-Source-1.0.0.zip'}
    assert br.asset_names('1.0.0', '20261015')['mpv'] == bootstrap.mpv_archive('20261015') == 'LuxAcris-mpv-20261015.zip'
    assert br.asset_names('1.0.0', '20261015')['mpv_source'] == 'LuxAcris-mpv-20261015-Source.zip'
    # the page the players open for a release (release_check), and the one the source offer names
    assert br.release_page('1.0.0') == release_check.release_page('v1.0.0')
    assert br.REPOSITORY == release_check.REPOSITORY
    names = (ROOT / 'docs/dev/names.md').read_text(encoding='utf-8')
    for kind, name in br.asset_names('<version>', '<build>').items():
        assert f'`{name}`' in names, name


def test_the_versions_and_the_changelog_agree():
    """The checkout's version is one, its CHANGELOG entry is the first (dated by the release's commit; a draft
    build takes it before), and PRIVACY.md describes it. What the release leaves out, while it does (LEFT_OUT),
    the entry says."""
    version = br.app_version()
    changelog = (ROOT / 'CHANGELOG.md').read_text(encoding='utf-8')
    heading, body = br.changelog_entry(changelog, version, draft=True)
    assert heading.startswith(f'## {version}') and body
    assert re.search(r'^## .*', changelog, re.MULTILINE).group(0) == heading
    assert f'This page describes version {version}.' in (ROOT / 'PRIVACY.md').read_text(encoding='utf-8')
    for name in br.LEFT_OUT:
        assert name in body, name
    assert not any('reshade' in name.lower() or 'deband' in name.lower() for name in br.asset_names(version).values())


def test_a_shader_pack_is_made_by_the_released_trees_own_script(tmp_path):
    """The pack comes from `root`, whatever checkout the release script was started from."""
    tree = tmp_path / 'tree'
    (tree / 'scripts').mkdir(parents=True)
    script = ("import sys, pathlib\n"
              "out = pathlib.Path(sys.argv[sys.argv.index('--out') + 1])\n"
              "v = sys.argv[sys.argv.index('--version') + 1]\n"
              "out.mkdir(parents=True, exist_ok=True)\n"
              "(out / f'LuxAcris-Shader-Pack-{v}.zip').write_text(str(pathlib.Path.cwd()))\n")
    (tree / 'scripts' / 'build_shader_pack.py').write_text(script)
    z = br.shader_pack(tree, tmp_path / 'out', VERSION)
    assert z == tmp_path / 'out' / f'LuxAcris-Shader-Pack-{VERSION}.zip' and Path(z.read_text()) == tree


def test_the_changelog_entry():
    """A release takes only `## <v> (YYYY-MM-DD)` with a real date; a draft any form."""
    assert br.changelog_entry(CHANGELOG, VERSION) == (f'## {VERSION} (2026-11-01)', 'The first release.\n\n- Plays files.')
    assert br.changelog_entry(CHANGELOG, '1.2.2', draft=True) == ('## 1.2.2', 'Older.')
    for heading in (f'## {VERSION}', f'## {VERSION} (unreleased)', f'## {VERSION} (Unreleased)',
                    f'## {VERSION} (2026-13-01)', f'## {VERSION} (2026-11-1)', f'## {VERSION} 2026-11-01',
                    f'## {VERSION} (2026-11-01) beta', f'## {VERSION} (date)'):
        text = CHANGELOG.replace(f'## {VERSION} (2026-11-01)', heading)
        with pytest.raises(SystemExit, match=re.escape(f'not "## {VERSION} (YYYY-MM-DD)"')):
            br.changelog_entry(text, VERSION)
        assert br.changelog_entry(text, VERSION, draft=True) == (heading, 'The first release.\n\n- Plays files.')
        assert not br.dated(heading, VERSION)
    assert br.dated(f'## {VERSION} (2026-11-01)', VERSION) and not br.dated('## 1.2.33 (2026-11-01)', VERSION)
    for missing in ('1.2', '2.0.0', '1.2.33'):
        with pytest.raises(SystemExit, match='no entry'):
            br.changelog_entry(CHANGELOG, missing)
    with pytest.raises(SystemExit, match='empty'):
        br.changelog_entry('## 1.2.3 (2026-11-01)\n\n## 1.2.2\nx\n', VERSION)


@pytest.mark.parametrize('bits', [32, 64])
def test_a_signature_is_read_from_the_program(tmp_path, bits):
    for signed in (False, True):
        exe = tmp_path / f'{signed}.exe'
        exe.write_bytes(_pe(signed, bits))
        assert br.is_signed(exe) is signed
    (tmp_path / 'x.exe').write_bytes(b'not a program' * 100)
    with pytest.raises(SystemExit, match='not a Windows program'):
        br.is_signed(tmp_path / 'x.exe')


def test_a_release_without_the_installer(repo):
    """Every file but the installer, from the commit: the source zip, the extension zip, the shader pack, the
    mpv build and the zips of the kept sources, each with its .sha256, SHA256SUMS over them, the notes and the
    record."""
    head = _git(repo, 'rev-parse', 'HEAD', text=True).strip()
    record = br.build(repo / 'dist' / 'release', installer='none', root=repo)
    folder = repo / 'dist' / 'release' / VERSION
    names = br.asset_names(VERSION)
    uploaded = [names['extension'], names['shader_pack'], names['source'], names['mpv'], names['mpv_source'],
                names['offer_source']]
    assert sorted(_files(folder)) == sorted([*uploaded, *(f'{n}.sha256' for n in uploaded), 'SHA256SUMS',
                                             'RELEASE-NOTES.md', 'release.json'])
    assert record == json.loads((folder / 'release.json').read_text()) == {
        'version': VERSION, 'tag': f'v{VERSION}', 'commit': head, 'page': br.release_page(VERSION), 'draft': False,
        'installer': 'none', 'signed': None, 'firefox': {'compatible':None, 'releases':[]}, 'files': {n: br.sha256(folder / n) for n in uploaded},
        'offer_sources': {OFFER_FILE: hashlib.sha256(OFFER_BYTES).hexdigest()},
        'mpv_sources': {MPV_FILE: hashlib.sha256(MPV_BYTES).hexdigest()}}
    sums = (folder / 'SHA256SUMS').read_bytes()
    assert sums == b''.join(f'{br.sha256(folder / n)}  {n}\n'.encode() for n in sorted(uploaded))
    for n in uploaded:
        assert (folder / f'{n}.sha256').read_bytes() == f'{br.sha256(folder / n)}  {n}\n'.encode()
    with zipfile.ZipFile(folder / names['source']) as z:
        assert f'commit {head}' in z.comment.decode() and 'CHANGELOG.md' in z.namelist()
    notes = (folder / 'RELEASE-NOTES.md').read_text(encoding='utf-8')
    assert notes.startswith('The first release.\n\n- Plays files.\n\n## Files\n')
    assert 'Older.' not in notes and names['installer'] not in notes and 'not signed' not in notes
    assert 'You can enable the Firefox connection in Setup.' in notes and 'needs Mozilla’s signature' in notes
    assert all(f'`{n}`' in notes for n in uploaded) and 'Get-FileHash' in notes
    rows = {line.split('`')[1]: line for line in notes.splitlines() if line.startswith('| `')}
    assert 'corresponding-source.txt' in rows[names['mpv_source']] and 'Qt' not in rows[names['mpv_source']]
    assert 'PyInstaller bootloader' in rows[names['offer_source']] and 'mpv' not in rows[names['offer_source']]


def test_the_signature_check_starts_a_copy_of_firefox_that_cannot_update_never_the_installed_one(tmp_path, monkeypatch):
    """The signature check starts the copy firefox_copy makes of the installed Firefox, never the installed one nor
    one on PATH (it would apply an update Firefox has staged and start again on the desktop); with no Firefox
    installed it starts nothing and says why."""
    import asyncio
    started, asked, copy = [], [], [tmp_path / 'firefox.exe']
    monkeypatch.setattr(br.shutil, 'which', lambda name: str(tmp_path / 'path' / 'firefox.exe'))
    monkeypatch.setattr(br.firefox_copy, 'own', lambda root: asked.append(root) or copy[0])

    async def start(program, *args, **kwargs):
        started.append(program)
        raise RuntimeError('started')
    monkeypatch.setattr(asyncio, 'create_subprocess_exec', start)
    with pytest.raises(RuntimeError, match='started'):
        asyncio.run(br.firefox_signature_result('true'))
    assert started == [copy[0]] and asked == [br.ROOT]
    copy[0] = None
    with pytest.raises(FileNotFoundError, match='install it'):
        asyncio.run(br.firefox_signature_result('true'))
    assert started == [tmp_path / 'firefox.exe']


def test_release_carries_the_returned_xpi_and_its_update_manifest(repo, tmp_path, monkeypatch):
    names = br.asset_names(VERSION)
    supplied = repo / 'dist/firefox-signed' / names['firefox']
    supplied.parent.mkdir(parents=True)
    expected = tmp_path / 'unsigned.xpi'
    with zipfile.ZipFile(expected, 'w') as archive:
        archive.writestr('manifest.json', '{}')
        archive.writestr('background.js', 'script')
    import shutil
    shutil.copyfile(expected, supplied)
    with zipfile.ZipFile(supplied, 'a') as archive:
        archive.writestr('META-INF/cose.sig', 'fixture')
    checked = []
    monkeypatch.setattr(br, 'verify_firefox_signature',
                        lambda path, version: checked.append((path.read_bytes(), version)))
    monkeypatch.setattr(br.firefox, 'submission', lambda *args: (expected, None))
    out = repo / 'dist/release'
    record = br.build(out, installer='none', root=repo)
    assert checked == [(supplied.read_bytes(), VERSION)]
    assert (out / VERSION / supplied.name).read_bytes() == supplied.read_bytes()
    digest = br.sha256(supplied)
    assert record['files'][supplied.name] == digest
    assert record['files'][names['updates']] == br.sha256(out / VERSION / names['updates'])
    assert json.loads((out / VERSION / names['updates']).read_bytes()) == {'addons': {'browser@luxacris.com': {
        'updates': [{'version': VERSION, 'update_hash': 'sha256:' + digest, 'update_link':
                     f'https://github.com/luxacris/luxacris/releases/download/v{VERSION}/{supplied.name}'}]}}}
    notes = (out / VERSION / br.NOTES).read_text(encoding='utf-8')
    assert supplied.name in notes and 'no Mozilla-signed package' not in notes
    with zipfile.ZipFile(supplied, 'w') as archive:
        archive.writestr('manifest.json', '{}')
        archive.writestr('background.js', 'different script')
    with pytest.raises(ValueError, match='differs from the submission'):
        br.build(out, installer='none', root=repo)
    assert not (out / VERSION / supplied.name).exists()


def test_the_manifest_mozilla_writes_again_is_compared_by_what_it_says(tmp_path, monkeypatch):
    """Mozilla writes manifest.json again when it signs, in its own layout: the release carries the signed add-on
    when its manifest differs from the submission's only in layout and key order, and refuses it when a manifest
    value, key or type differs, or another file differs at all, is added or is missing."""
    manifest = {'manifest_version': 3, 'version': VERSION,
                'content_scripts': [{'js': ['background.js'], 'all_frames': True}],
                'browser_specific_settings': {'gecko': {'id': 'x@y'}}}
    built = tmp_path / 'unsigned.xpi'
    with zipfile.ZipFile(built, 'w') as archive:
        archive.writestr('manifest.json', json.dumps(manifest, indent=2) + '\n')
        archive.writestr('background.js', 'script')
    monkeypatch.setattr(br, 'verify_firefox_signature', lambda path, version: None)
    monkeypatch.setattr(br.firefox, 'submission', lambda *args: (built, None))
    root, folder, names = tmp_path / 'root', tmp_path / 'release', br.asset_names(VERSION)
    supplied = root / 'dist/firefox-signed' / names['firefox']
    supplied.parent.mkdir(parents=True)
    (root / 'installer').mkdir()
    (root / 'installer/firefox-releases.json').write_text('[]\n', encoding='utf-8')
    folder.mkdir()

    def signed(text, files):
        with zipfile.ZipFile(supplied, 'w') as archive:
            archive.writestr('META-INF/cose.sig', 'fixture')
            archive.writestr('manifest.json', text)
            for name, data in files.items():
                archive.writestr(name, data)

    same = {'background.js': 'script'}
    # another key order and indent, no line break at the end
    signed(json.dumps(dict(reversed(manifest.items())), indent=4), same)
    br.write_firefox_release(root, 'HEAD', VERSION, folder, names)
    assert (folder / supplied.name).read_bytes() == supplied.read_bytes()
    (folder / supplied.name).unlink()
    for changed, files in (({**manifest, 'version': '1.2.4'}, same), ({**manifest, 'optional_permissions': []}, same),
                           ({**manifest, 'browser_specific_settings': {'gecko': {'id': 'x@z'}}}, same),
                           ({**manifest, 'content_scripts': [{'js': ['background.js'], 'all_frames': 1}]}, same),
                           (manifest, {'background.js': 'script\n'}), (manifest, {**same, 'extra.js': 'script'}),
                           (manifest, {})):
        signed(json.dumps(changed, indent=2) + '\n', files)
        with pytest.raises(ValueError, match='differs from the submission'):
            br.write_firefox_release(root, 'HEAD', VERSION, folder, names)
        assert not (folder / supplied.name).exists()


def test_the_same_commit_gives_the_same_files(repo, tmp_path, monkeypatch):
    """Built twice, in two checkouts of the commit at other times: every file the same, byte for byte."""
    br.build(repo / 'dist' / 'release', installer='none', root=repo)
    first = _files(repo / 'dist/release' / VERSION)
    other = tmp_path / 'other'
    subprocess.run(['git', 'clone', '-q', '-c', 'core.autocrlf=false', str(repo), str(other)], check=True)
    # The second checkout and build an hour later (zip times count in 2 s steps): no file may carry either time.
    later = 3600
    for path in other.rglob('*'):
        if path.is_file() and '.git' not in path.relative_to(other).parts:
            stat = path.stat()
            os.utime(path, (stat.st_atime + later, stat.st_mtime + later))
    clock = time.time
    monkeypatch.setattr(time, 'time', lambda: clock() + later)
    for name in ('localtime', 'gmtime'):
        monkeypatch.setattr(time, name, lambda secs=None, real=getattr(time, name): real(
            time.time() if secs is None else secs))
    br.build(other / 'dist' / 'release', installer='none', root=other)
    assert _files(other / 'dist/release' / VERSION) == first


def test_the_installer_of_this_commit(repo):
    """--installer reuse: the installer dist/ holds, made from this commit, beside the others; unsigned, and
    the notes say so. Its source zip is the commit's, byte for byte the release's."""
    head = _git(repo, 'rev-parse', 'HEAD', text=True).strip()
    setup = _built_installer(repo, head)
    record = br.build(repo / 'dist' / 'release', installer='reuse', root=repo)
    folder = repo / 'dist' / 'release' / VERSION
    assert (folder / setup.name).read_bytes() == setup.read_bytes() and record['signed'] is False
    assert record['files'][setup.name] == br.sha256(setup) and len(record['files']) == 7
    assert f'{br.sha256(setup)}  {setup.name}\n' in (folder / 'SHA256SUMS').read_text()
    notes = (folder / 'RELEASE-NOTES.md').read_text(encoding='utf-8')
    assert f'`{setup.name}`' in notes and 'The installer is not signed.' in notes
    setup.write_bytes(_pe(signed=True))
    setup.with_suffix('.exe.sha256').write_text(f'{br.sha256(setup)}  {setup.name}\n')
    assert br.build(repo / 'dist' / 'release', installer='reuse', root=repo)['signed'] is True
    assert 'not signed' not in (folder / 'RELEASE-NOTES.md').read_text(encoding='utf-8')


def test_an_installer_from_elsewhere_is_refused(repo):
    head = _git(repo, 'rev-parse', 'HEAD', text=True).strip()
    out = repo / 'dist' / 'release'
    with pytest.raises(SystemExit, match='No installer'):
        br.build(out, installer='reuse', root=repo)
    setup = _built_installer(repo, 'f' * 40, source=b'a zip')
    with pytest.raises(SystemExit, match='was built from ffffffffff'):
        br.build(out, installer='reuse', root=repo)
    info = repo / 'dist/bundle/LuxAcris/build-info.json'
    info.write_text(json.dumps({'version': VERSION, 'source_commit': head}))
    setup.write_bytes(_pe() + b'changed')                              # not the file its checksum names
    with pytest.raises(SystemExit, match='does not match'):
        br.build(out, installer='reuse', root=repo)
    setup.with_suffix('.exe.sha256').write_text(f'{br.sha256(setup)}  {setup.name}\n')
    info.write_text(json.dumps({'version': VERSION, 'source_commit': head,
                                'source_offer_unfilled': ['[FILL IN: an address]']}))
    os.utime(setup, (info.stat().st_mtime + 5,) * 2)
    with pytest.raises(SystemExit, match='fields to fill in'):
        br.build(out, installer='reuse', root=repo)
    info.write_text(json.dumps({'version': VERSION, 'source_commit': head}))
    os.utime(setup, (info.stat().st_mtime - 5,) * 2)                    # a build that did not finish
    with pytest.raises(SystemExit, match='older than its bundle'):
        br.build(out, installer='reuse', root=repo)
    os.utime(setup, (info.stat().st_mtime + 5,) * 2)
    (repo / 'dist/bundle/LuxAcris' / br.bi.SOURCE_ARCHIVE).write_bytes(b'another zip')
    with pytest.raises(SystemExit, match="not the commit's source zip"):
        br.build(out, installer='reuse', root=repo)


def test_a_tree_that_is_not_the_commit_is_refused(repo):
    (repo / 'CHANGELOG.md').write_text(CHANGELOG + 'more\n')
    with pytest.raises(SystemExit, match='differs from commit'):
        br.build(repo / 'dist' / 'release', installer='none', root=repo)
    _git(repo, 'checkout', '--', 'CHANGELOG.md')
    (repo / 'new.txt').write_text('untracked')
    with pytest.raises(SystemExit, match='differs from commit'):
        br.build(repo / 'dist' / 'release', installer='none', root=repo)


def test_the_versions_must_agree(repo):
    manifest = repo / 'edge-extension/manifest.json'
    manifest.write_text(json.dumps({'manifest_version': 3, 'version': '1.2.4'}))
    _commit(repo, 'two')
    with pytest.raises(SystemExit, match='must match'):
        br.build(repo / 'dist' / 'release', installer='none', root=repo)


def test_an_unreleased_entry_makes_a_draft_only(repo):
    """A draft's notes say it is not for publishing, and that the entry is not dated only when so."""
    notes = repo / 'dist' / 'release' / VERSION / 'RELEASE-NOTES.md'
    assert br.build(repo / 'dist' / 'release', installer='none', draft=True, root=repo)['draft'] is True
    assert notes.read_text(encoding='utf-8').startswith('**Draft, not for publishing:** a trial build (--draft).\n')
    (repo / 'CHANGELOG.md').write_text(CHANGELOG.replace('(2026-11-01)', '(unreleased)'))
    _commit(repo, 'two')
    with pytest.raises(SystemExit, match='YYYY-MM-DD'):
        br.build(repo / 'dist' / 'release', installer='none', root=repo)
    assert br.build(repo / 'dist' / 'release', installer='none', draft=True, root=repo)['draft'] is True
    text = notes.read_text(encoding='utf-8')
    assert text.startswith('**Draft, not for publishing:** the CHANGELOG entry is not dated yet.\n')
    assert 'The first release.' in text


def test_what_a_build_is_good_for():
    record = {'version': VERSION, 'commit': 'c' * 40, 'draft': False, 'installer': 'build', 'signed': True}
    assert br.next_step(record) == f'Next: docs/dev/release.md, from step 4; tag v{VERSION} at cccccccccc.'
    assert br.next_step({**record, 'signed': False}).endswith('The installer is not signed (INSTALLER.md, Build: '
                                                              '--sign-command).')
    for changes, why in (({'draft': True}, 'a draft (--draft)'),
                         ({'installer': 'none', 'signed': None}, 'no installer (--installer none)'),
                         ({'draft': True, 'installer': 'none'}, 'a draft (--draft) and no installer')):
        text = br.next_step({**record, **changes})
        assert text.startswith(f'Not a release: {why}') and 'Do not upload or tag it' in text and 'tag v' not in text


def test_an_earlier_folder_loses_only_the_scripts_own_files(repo):
    """Rebuilt over its own output, the folder holds the new files; over anything else, the validation
    results above all, the build stops, and --replace moves the folder aside whole, deleting nothing."""
    out = repo / 'dist' / 'release'
    folder = out / VERSION
    br.build(out, installer='none', root=repo)
    (folder / 'RELEASE-NOTES.md').write_text('stale')
    br.build(out, installer='none', root=repo)                     # its own files only: rebuilt in place
    assert (folder / 'RELEASE-NOTES.md').read_text(encoding='utf-8').startswith('The first release.')
    validated = folder / f'LuxAcris-Setup-{VERSION}-x64.exe'
    validated.write_bytes(_pe())                                   # the installer that was validated
    (folder / 'validation').mkdir()
    (folder / 'validation' / 'test_tiers.log').write_text('3883 passed')
    before = _files(folder)
    with pytest.raises(SystemExit, match='validation'):
        br.build(out, installer='none', root=repo)
    assert _files(folder) == before
    for stray in ('notes-by-hand.txt', 'LuxAcris-Setup-9.9.9-x64.exe'):
        (folder / 'validation').rename(repo / 'dist' / 'kept')     # the stray file alone
        (folder / stray).write_text('mine')
        with pytest.raises(SystemExit, match=re.escape(stray)):
            br.build(out, installer='none', root=repo)
        (folder / stray).unlink()
        (repo / 'dist' / 'kept').rename(folder / 'validation')
    br.build(out, installer='none', root=repo, replace=True)
    aside = [p for p in out.iterdir() if p.name.startswith(f'{VERSION}.replaced-')]
    assert len(aside) == 1 and _files(aside[0]) == before          # moved whole: nothing deleted
    assert 'validation/test_tiers.log' not in _files(folder) and (folder / 'SHA256SUMS').is_file()


def test_the_extension_zip(repo, tmp_path):
    """For Load unpacked: the commit's extension folder under extension/ with the licence texts it carries
    (extension_licences.TEXTS) inside it, the README with the version beside it; every entry dated by the
    commit."""
    head = _git(repo, 'rev-parse', 'HEAD', text=True).strip()
    (repo / 'edge-extension/untracked.js').write_text('not in the commit')
    target = tmp_path / f'LuxAcris-Extension-{VERSION}.zip'
    br.write_extension_zip(target, VERSION, repo, head)
    folder = f'LuxAcris-Extension-{VERSION}'
    with zipfile.ZipFile(target) as z:
        assert sorted(z.namelist()) == sorted(f'{folder}/{n}' for n in (
            'README.txt', 'extension/manifest.json', 'extension/background.js', 'extension/icons/app-16.png',
            *(f'extension/{name}' for name in br.extension_licences.TEXTS)))
        assert z.read(f'{folder}/README.txt') == f'The extension, version {VERSION}.\nLoad unpacked.\n'.encode()
        for name, path in br.extension_licences.TEXTS.items():
            assert z.read(f'{folder}/extension/{name}') == (repo / path).read_bytes(), name
        assert z.read(f'{folder}/extension/background.js') == (repo / 'edge-extension/background.js').read_bytes()
        stamp = {info.date_time for info in z.infolist()}
    committed = int(_git(repo, 'show', '-s', '--format=%ct', head, text=True))
    when = time.gmtime(committed)
    assert stamp == {(*when[:5], when[5] - when[5] % 2)}       # a zip keeps even seconds


@pytest.mark.parametrize('name, data', [('edge-extension/key.pem', b'x'), ('edge-extension/luxacris.crx', b'x'),
                                        ('edge-extension/notes.txt', b'-----BEGIN ' + br.PRIVATE_KEY)])
def test_a_key_never_enters_the_extension_zip(repo, tmp_path, name, data):
    (repo / name).write_bytes(data)
    head = _commit(repo, 'key')
    with pytest.raises(SystemExit, match='never carries the private key'):
        br.write_extension_zip(tmp_path / 'x.zip', VERSION, repo, head)
    assert not (tmp_path / 'x.zip').exists()


@pytest.mark.parametrize('name', ['edge-extension/NOTICE', 'edge-extension/licenses/apache-2.0.txt'])
def test_a_file_of_the_extension_s_own_where_a_licence_text_goes_stops_the_zip(repo, tmp_path, name):
    (repo / name).parent.mkdir(parents=True, exist_ok=True)
    (repo / name).write_text('its own')
    head = _commit(repo, 'clash')
    with pytest.raises(SystemExit, match="files of its own at .*where its licence texts go"):
        br.write_extension_zip(tmp_path / 'x.zip', VERSION, repo, head)
    assert not (tmp_path / 'x.zip').exists()


@pytest.mark.skipif(not (ROOT / '.git').exists(), reason='needs a git checkout (a source zip has none)')
def test_the_extension_zip_of_this_checkout_carries_every_licence_its_files_name(tmp_path):
    """The real extension of HEAD: no key, and each licence its files' SPDX lines (or REUSE.toml, for the
    icons) name has its text in the zip's extension folder, beside NOTICE."""
    version = json.loads(_git(ROOT, 'show', 'HEAD:edge-extension/manifest.json'))['version']
    target = tmp_path / f'LuxAcris-Extension-{version}.zip'
    names = br.write_extension_zip(target, version, ROOT, 'HEAD')
    folder = f'LuxAcris-Extension-{version}'
    spdx = re.compile(re.escape(TAG) + rb'([A-Za-z0-9.+-]+)')
    found = {'Apache-2.0', 'LicenseRef-LuxAcris-Logo'}          # REUSE.toml: the icons, the app icons
    with zipfile.ZipFile(target) as z:
        for name in names:
            if name.startswith(f'{folder}/extension/'):
                found |= {m.decode() for m in spdx.findall(z.read(name)[:400])}
        for licence in found:
            assert f'{folder}/extension/LICENSES/{licence}.txt' in names, licence
        assert f'{folder}/extension/NOTICE' in names and f'{folder}/extension/manifest.json' in names
        assert not [name for name in names if name.startswith((f'{folder}/LICENSES/', f'{folder}/NOTICE'))]
        assert 'LuxAcris-Setup-' in z.read(f'{folder}/README.txt').decode()


def test_the_offer_sources_are_for_the_versions_the_build_pins():
    """installer/offer-sources.json records the versions the build pins (Qt and PySide6 at QT_VERSION,
    PyInstaller at pyproject.toml's pin): a bump fails here until the kept sources are updated. Each file is
    named for its part's version, comes from that part's official origin, and is pinned by size and SHA-256."""
    manifest = br.offer_manifest()
    assert manifest['versions'] == br.pinned_versions()
    origins = {'Qt': 'https://download.qt.io/official_releases/qt/',
               'PySide6': 'https://download.qt.io/official_releases/QtForPython/pyside6/',
               'PyInstaller': 'https://files.pythonhosted.org/packages/'}
    names = {'Qt': 'qt', 'PySide6': 'pyside-setup', 'PyInstaller': 'pyinstaller'}
    parts = set()
    for name, entry in manifest['files'].items():
        part = entry['part']
        version = manifest['versions'][part]
        parts.add(part)
        assert name.startswith(names[part]) and f'-{version}.' in name, name
        assert entry['url'].startswith(origins[part]) and entry['url'].endswith('/' + name), name
        assert part == 'PyInstaller' or version in entry['url'].rsplit('/', 1)[0], name     # its release folder
        assert re.fullmatch('[0-9a-f]{64}', entry['sha256']) and isinstance(entry['size'], int) and entry['size'] > 0
        assert entry['covers'] and isinstance(entry['shipped'], list)
    assert parts == set(origins)
    assert f"qtbase-everywhere-src-{manifest['versions']['Qt']}.tar.xz" in manifest['files']
    offer = (ROOT / 'installer/source-offer.txt').read_text(encoding='utf-8')
    assert all(words in offer for words in ('Qt $qt_version', 'shiboken6', 'PyInstaller $pyinstaller_version'))


def test_a_release_stops_unless_the_offer_sources_are_kept(repo, tmp_path, monkeypatch):
    """A file missing or changed in the store, or pins for other versions, stop a release; a draft builds and
    its record lists what is wrong, and says it is not a release."""
    store = Path(os.environ['LUXACRIS_SOURCE_OFFER'])
    out = repo / 'dist' / 'release'
    (store / OFFER_FILE).write_bytes(b'the sourcE')
    with pytest.raises(SystemExit, match='not the file installer/offer-sources.json pins'):
        br.build(out, installer='none', root=repo)
    (store / OFFER_FILE).unlink()
    with pytest.raises(SystemExit, match=f'{re.escape(OFFER_FILE)} is not in'):
        br.build(out, installer='none', root=repo)
    record = br.build(out, installer='none', root=repo, draft=True)
    assert record['offer_sources'] == {} and record['offer_sources_missing'] == {OFFER_FILE: 'missing'}
    assert "the written offer's sources not all kept" in br.next_step(record)
    (store / OFFER_FILE).write_bytes(b'the sourcE')
    assert br.build(out, installer='none', root=repo, draft=True)['offer_sources_missing'] == {OFFER_FILE: 'differs'}
    other = tmp_path / 'elsewhere'
    other.mkdir()
    (other / OFFER_FILE).write_bytes(OFFER_BYTES)
    record = br.build(out, installer='none', root=repo, store=other)
    assert record['offer_sources'] == {OFFER_FILE: hashlib.sha256(OFFER_BYTES).hexdigest()}
    assert 'offer_sources_missing' not in record
    monkeypatch.setattr(br.bi, 'QT_VERSION', '9.9.9')
    with pytest.raises(SystemExit, match='is for Qt .*, the build ships 9.9.9'):
        br.build(out, installer='none', root=repo, store=other)
    record = br.build(out, installer='none', root=repo, store=other, draft=True)
    assert record['offer_sources_missing'] == {'Qt 9.9.9': 'missing', 'PySide6 9.9.9': 'missing'}
    assert str(other) not in json.dumps(record)                  # no local path in the record


def test_a_release_stops_unless_the_mpv_builds_sources_are_kept(repo):
    """The sources of the mpv build and its libraries the offer promises: each file corresponding-source.txt
    names, in the runtime archive under the pinned release. One missing or changed stops a release; a draft
    builds, its record lists them, and it says it is not a release."""
    kept = Path(os.environ['LUXACRIS_RUNTIME_ARCHIVE']) / 'mpv-patched' / br.bi.MPV_RELEASE / 'source' / MPV_FILE
    out = repo / 'dist' / 'release'
    kept.write_bytes(b'libass sourcE')
    with pytest.raises(SystemExit, match=r'is not the file installer/mpv-patches/corresponding-source\.txt records'):
        br.build(out, installer='none', root=repo)
    kept.unlink()
    with pytest.raises(SystemExit, match=f"mpv build the written offer promises .*{re.escape(MPV_FILE)} is not in"):
        br.build(out, installer='none', root=repo)
    record = br.build(out, installer='none', root=repo, draft=True)
    assert record['mpv_sources'] == {} and record['mpv_sources_missing'] == {MPV_FILE: 'missing'}
    assert "the mpv build's sources not all kept" in br.next_step(record)
    assert str(kept.parent) not in json.dumps(record)            # no local path in the record
    kept.write_bytes(MPV_BYTES)
    assert 'mpv_sources_missing' not in br.build(out, installer='none', root=repo)


def test_the_source_zips(repo, monkeypatch):
    """The mpv build's kept sources with its record as committed, and the offer's archives (no other file of its
    store): each zip under one folder named as it, its entries in name order, stored, dated PACKED_AT, mode
    0o100644; each source whole when it is copied in several blocks."""
    monkeypatch.setattr(br, 'COPY_BLOCK', 4)
    store = Path(os.environ['LUXACRIS_SOURCE_OFFER'])
    ffmpeg, bootloader = b'ffmpeg source', b'bootloader source'
    (br.mpv_source_folder() / 'ffmpeg-1.tar.gz').write_bytes(ffmpeg)
    (br.mpv_source_folder() / 'unnamed-0.tar.gz').write_bytes(b'not in the record')
    (store / 'pyinstaller-0.tar.gz').write_bytes(bootloader)
    (store / 'qtwebengine-everywhere-src-0.tar.xz').write_bytes(b'no longer offered')
    record = MPV_CORRESPONDING + f'{hashlib.sha256(ffmpeg).hexdigest()}  ffmpeg-1.tar.gz  https://example.invalid/f\n'
    (repo / br.MPV_CORRESPONDING).write_bytes(record.encode())          # libass first: not in name order
    (repo / br.MPV_PINS).write_text(_pins(record))
    manifest = {**OFFER_MANIFEST, 'files': {**OFFER_MANIFEST['files'], 'pyinstaller-0.tar.gz': {
        'part': 'PyInstaller', 'url': 'https://files.pythonhosted.org/p', 'size': len(bootloader),
        'sha256': hashlib.sha256(bootloader).hexdigest(), 'shipped': []}}}    # qtbase first: not in name order
    (repo / br.OFFER_SOURCES).write_text(json.dumps(manifest))
    _commit(repo, 'two sources each', amend=True)
    # a Windows checkout's record: CRLF in the tree, LF in the commit, the tree still clean
    (repo / br.MPV_CORRESPONDING).unlink()
    _git(repo, 'checkout', '--', br.MPV_CORRESPONDING)
    assert (repo / br.MPV_CORRESPONDING).read_bytes() == record.replace('\n', '\r\n').encode()
    assert _git(repo, 'status', '--porcelain') == b''
    br.build(repo / 'dist' / 'release', installer='none', root=repo)
    folder = repo / 'dist' / 'release' / VERSION
    names = br.asset_names(VERSION)
    mpv, offer = f'LuxAcris-mpv-{br.bi.MPV_RELEASE}-Source', f'LuxAcris-Qt-PyInstaller-Source-{VERSION}'
    expected = {names['mpv_source']: {f'{mpv}/corresponding-source.txt': record.encode(),
                                      f'{mpv}/ffmpeg-1.tar.gz': ffmpeg, f'{mpv}/{MPV_FILE}': MPV_BYTES},
                names['offer_source']: {f'{offer}/pyinstaller-0.tar.gz': bootloader,
                                        f'{offer}/{OFFER_FILE}': OFFER_BYTES}}
    for name, entries in expected.items():
        with zipfile.ZipFile(folder / name) as z:
            assert z.namelist() == list(entries), name
            for info in z.infolist():
                assert z.read(info) == entries[info.filename], info.filename
                assert (info.compress_type, info.date_time, info.create_system, info.external_attr >> 16) == (
                    zipfile.ZIP_STORED, br.mpv_update.PACKED_AT, 3, 0o100644), info.filename


def test_a_draft_with_sources_missing_leaves_their_zip_out(repo, monkeypatch):
    """A source zip is written whole or not at all: a draft without one of the mpv build's sources, or one of the
    offer's (a file, or the sources of the versions the build ships), has no such zip, nor its checksum or its row
    in the notes; the other zip is there."""
    out = repo / 'dist' / 'release'
    folder = out / VERSION
    names = br.asset_names(VERSION)
    mpv_file, offer_file = br.mpv_source_folder() / MPV_FILE, Path(os.environ['LUXACRIS_SOURCE_OFFER']) / OFFER_FILE
    _more_sources(repo, mpv={'zz-1.tar.gz': b'zz'}, offer={'qtsvg-everywhere-src-0.tar.xz': b'svg'})   # still kept

    def zips():
        record = br.build(out, installer='none', root=repo, draft=True)
        sums, notes = (folder / 'SHA256SUMS').read_text(), (folder / 'RELEASE-NOTES.md').read_text(encoding='utf-8')
        found = {kind for kind in ('mpv_source', 'offer_source') if (folder / names[kind]).is_file()}
        for kind in ('mpv_source', 'offer_source'):
            assert {names[kind] in record['files'], names[kind] in sums, names[kind] in notes,
                    (folder / f'{names[kind]}.sha256').is_file()} == {kind in found}, kind
        return found
    assert zips() == {'mpv_source', 'offer_source'}
    mpv_file.unlink()
    assert zips() == {'offer_source'}
    mpv_file.write_bytes(MPV_BYTES)
    offer_file.unlink()
    assert zips() == {'mpv_source'}
    offer_file.write_bytes(OFFER_BYTES)
    with monkeypatch.context() as patch:
        patch.setattr(br.bi, 'QT_VERSION', '9.9.9')                 # every file kept, but for another Qt
        assert zips() == {'mpv_source'}


@pytest.mark.parametrize('kind', ['mpv_source', 'offer_source'])
def test_a_source_that_changes_after_its_check_stops_the_build(repo, monkeypatch, kind):
    """Each kept source is hashed again as it is copied into its zip: one that changed since its check (here
    between the check and the copy, keeping its size; not the last file its zip copies) stops a release and a
    draft, naming it, and leaves no zip."""
    check, path, data = (('mpv_sources', br.mpv_source_folder() / MPV_FILE, MPV_BYTES) if kind == 'mpv_source' else
                         ('offer_sources', Path(os.environ['LUXACRIS_SOURCE_OFFER']) / OFFER_FILE, OFFER_BYTES))
    monkeypatch.setattr(br, 'COPY_BLOCK', 4)                 # the change (the last byte) past the first block
    _more_sources(repo, mpv={'zz-1.tar.gz': b'zz'}, offer={'qtsvg-everywhere-src-0.tar.xz': b'svg'})   # copied after
    real = getattr(br, check)

    def checked_then_changed(*args, **kwargs):
        found = real(*args, **kwargs)
        path.write_bytes(data[:-1] + b'!')
        return found
    monkeypatch.setattr(br, check, checked_then_changed)
    out = repo / 'dist' / 'release'
    target = out / VERSION / br.asset_names(VERSION)[kind]
    for draft in (False, True):
        path.write_bytes(data)
        with pytest.raises(SystemExit, match=re.escape(f'{path} changed after the build checked it')):
            br.build(out, installer='none', root=repo, draft=draft)
        assert not target.exists()
    monkeypatch.setattr(br, check, real)
    path.write_bytes(data)
    br.build(out, installer='none', root=repo)
    assert target.is_file()


def test_a_file_at_githubs_limit_stops_the_build(repo, monkeypatch):
    """GitHub takes a release's files under 2 GiB: each uploaded file at the limit (here made small), the installer
    and the source zips among them, stops a release and a draft, named with its size, and no file under it is
    named; with every file under it, the build goes on."""
    assert br.GITHUB_LIMIT == 2 * 1024 ** 3
    _built_installer(repo, _git(repo, 'rev-parse', 'HEAD', text=True).strip())
    out = repo / 'dist' / 'release'
    files = br.build(out, installer='reuse', root=repo)['files']
    sizes = {name: (out / VERSION / name).stat().st_size for name in files}
    assert sorted(sizes) == sorted(n for kind, n in br.asset_names(VERSION).items() if kind not in ('firefox', 'updates'))
    largest = max(sizes, key=sizes.get)
    assert list(sizes.values()).count(sizes[largest]) == 1
    for limit in (min(sizes.values()), sizes[largest]):
        monkeypatch.setattr(br, 'GITHUB_LIMIT', limit)
        for draft in (False, True):
            with pytest.raises(SystemExit, match='GitHub takes no release file') as stop:
                br.build(out, installer='reuse', root=repo, draft=draft)
            assert {name for name in sizes if f'{name} ({sizes[name]} bytes)' in str(stop.value)} == {
                name for name in sizes if sizes[name] >= limit}
    monkeypatch.setattr(br, 'GITHUB_LIMIT', sizes[largest] + 1)
    assert br.build(out, installer='reuse', root=repo)['files'] == files


def test_a_source_zip_that_stops_on_any_error_leaves_nothing(tmp_path):
    """A source that cannot be read (here gone after its check), after other entries were written: the error
    goes on, and no zip is left."""
    target = tmp_path / 'LuxAcris-x-Source.zip'
    with pytest.raises(OSError):
        br.write_source_zip(target, {'a.txt': b'a record', 'b.tar.gz': (tmp_path / 'gone.tar.gz', '0' * 64)})
    assert not target.exists()


def test_the_mpv_source_zip_carries_the_builds_own_record(repo):
    """A committed corresponding-source.txt that is not the one installer/mpv-patches/SHA256SUMS pins for the
    build (here naming the same files) stops a release and a draft, before any file is written."""
    (repo / br.MPV_CORRESPONDING).write_text(MPV_CORRESPONDING + '\n')
    _commit(repo, 'another record', amend=True)
    out = repo / 'dist' / 'release'
    for draft in (False, True):
        with pytest.raises(SystemExit, match=re.escape(f'{br.MPV_CORRESPONDING} is not the record {br.MPV_PINS} pins')):
            br.build(out, installer='none', root=repo, draft=draft)
        assert not (out / VERSION).exists()
    (repo / br.MPV_PINS).write_text(_pins(MPV_CORRESPONDING + '\n'))
    _commit(repo, 'its pin', amend=True)
    assert br.build(out, installer='none', root=repo)['files']


def test_the_offers_name_the_source_zips_of_their_release():
    """The installer's written offer names the release's source zips, and the mpv build's offer the two that
    hold its source, as the release names them; no field is left in either."""
    names = br.asset_names(VERSION)
    offer = br.bi.source_offer(VERSION, br.bi.pyinstaller_pin())
    mpv = br.mpv_offer_text(VERSION)
    assert all(names[kind] in offer for kind in ('source', 'mpv_source', 'offer_source'))
    assert names['mpv_source'] in mpv and names['source'] in mpv
    assert '$' not in offer and '$' not in mpv


def test_the_mpv_sources_the_release_checks_are_the_pinned_builds(tmp_path):
    """The record the release checks is the build's (archive_runtime.py copies the same names), with the mpv
    tarball the installer's Source/ carries among them; a line that is not "<SHA-256>  <file>  <address>"
    stops, naming it."""
    names = [line.split('  ')[1] for line in (ROOT / br.MPV_CORRESPONDING).read_text(encoding='utf-8').splitlines()
             if line.strip()]
    assert len(names) == len(set(names)) > 1
    assert set(br.bi.MPV_SOURCE) - {name for name in br.bi.MPV_SOURCE if name.endswith('.patch')} <= set(names)
    record = tmp_path / br.MPV_CORRESPONDING
    record.parent.mkdir(parents=True)
    record.write_text(f'{"0" * 64}  a.tar.gz  https://example.invalid/a\n\nb.tar.gz https://example.invalid/b\n',
                      encoding='utf-8')
    with pytest.raises(SystemExit, match=r"corresponding-source\.txt:3 is not .*'b\.tar\.gz https"):
        br.mpv_sources(root=tmp_path, archive=tmp_path / 'archive', release='r1')


def test_a_qt_file_no_kept_source_covers_stops_a_release(repo):
    """A synthetic bundle: the files the manifest's patterns and its not-offered list match pass; one more Qt
    DLL or plugin under _internal/PySide6 or _internal/shiboken6 stops a release, and a draft records it."""
    head = _git(repo, 'rev-parse', 'HEAD', text=True).strip()
    _built_installer(repo, head)
    internal = repo / 'dist' / 'bundle' / 'LuxAcris' / '_internal'
    for name in ('PySide6/Qt6Core.dll', 'PySide6/plugins/platforms/qwindows.dll', 'PySide6/opengl32sw.dll',
                 'other/Qt6Qml.dll'):                         # outside the scope: not the offer's
        (internal / name).parent.mkdir(parents=True, exist_ok=True)
        (internal / name).write_bytes(b'x')
    out = repo / 'dist' / 'release'
    assert 'offer_sources_uncovered' not in br.build(out, installer='reuse', root=repo)
    names = br.asset_names(VERSION)
    assert (out / VERSION / names['offer_source']).is_file()
    for name in ('PySide6/Qt6Qml.dll', 'shiboken6/shiboken6.abi3.dll', 'PySide6/plugins/imageformats/qgif.dll'):
        (internal / name).parent.mkdir(parents=True, exist_ok=True)
        (internal / name).write_bytes(b'x')
    with pytest.raises(SystemExit, match='no source in installer/offer-sources.json covers'):
        br.build(out, installer='reuse', root=repo)
    record = br.build(out, installer='reuse', root=repo, draft=True)
    assert record['offer_sources_uncovered'] == ['_internal/PySide6/Qt6Qml.dll',
                                                 '_internal/PySide6/plugins/imageformats/qgif.dll',
                                                 '_internal/shiboken6/shiboken6.abi3.dll']
    assert 'Qt or PySide6 files without a kept source' in br.next_step(record)
    assert not (out / VERSION / names['offer_source']).exists() and names['offer_source'] not in record['files']
    assert (out / VERSION / names['mpv_source']).is_file()             # its source zip is whole still


def test_the_offer_sources_cover_every_qt_file_the_build_freezes(tmp_path):
    """The real manifest against the frozen bundle of 2026-10-20: every file under _internal/PySide6 and
    _internal/shiboken6 is covered by one archive or not offered, and every pattern matches a file."""
    manifest = br.offer_manifest()
    for name in FROZEN_2026_10_20:
        path = tmp_path / '_internal' / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'x')
    assert br.uncovered(tmp_path, manifest) == []
    archives = {name: [f for f in FROZEN_2026_10_20 if any(br.fnmatch.fnmatchcase(f, p) for p in entry['shipped'])]
                for name, entry in manifest['files'].items()}
    for name, entry in manifest['files'].items():
        assert all(any(br.fnmatch.fnmatchcase(f, p) for f in FROZEN_2026_10_20) for p in entry['shipped']), name
    covered = [f for files in archives.values() for f in files]
    assert len(covered) == len(set(covered))                      # one archive per file
    assert all(any(br.fnmatch.fnmatchcase(f, p) for f in FROZEN_2026_10_20) for p in manifest['not_offered'])
    assert not set(covered) & {f for f in FROZEN_2026_10_20
                               if any(br.fnmatch.fnmatchcase(f, p) for p in manifest['not_offered'])}


def test_the_offer_store_is_named_by_a_switch(monkeypatch, tmp_path):
    """LUXACRIS_SOURCE_OFFER; empty, it counts as unset (the public default), as a machine's settings may
    leave an empty switch; without LOCALAPPDATA, the folder under the home folder."""
    local = {'LOCALAPPDATA': 'C:/Users/u/AppData/Local'}
    assert br.offer_store({'LUXACRIS_SOURCE_OFFER': 'X:/kept', **local}) == Path('X:/kept')
    assert br.offer_store(local) == Path('C:/Users/u/AppData/Local/LuxAcris/source-offer')
    assert br.offer_store({'LUXACRIS_SOURCE_OFFER': '', **local}) == br.offer_store(local)
    monkeypatch.setattr(Path, 'home', classmethod(lambda cls: tmp_path))
    assert br.offer_store({}) == tmp_path / 'AppData' / 'Local' / 'LuxAcris' / 'source-offer'
    assert br.offer_store({'LUXACRIS_SOURCE_OFFER': ''}) == br.offer_store({})


def test_the_tests_never_reach_the_kept_stores():
    """The runtime archive and the offer's store are folders of the test run's own (tests/conftest.py), also
    where a module reads them at import, whatever the machine sets."""
    import tempfile
    import archive_runtime
    temp = Path(tempfile.gettempdir()).resolve()
    for found in (br.offer_store(), archive_runtime.archive_root(), archive_runtime.ARCHIVE,
                  br.bi.MPV_SOURCE_ARCHIVE):
        assert temp in Path(found).resolve().parents, found


def test_only_store_folders_a_test_run_made_are_kept(tmp_path):
    """A value of the switches is kept for the run only in a folder of the system temp that a run marked as its
    own: any other folder of the temp, or one outside it, gives the run folders of its own."""
    from conftest import STORES_MARK, made_by_a_run
    folder = tmp_path / 'stores'
    folder.mkdir()
    assert not made_by_a_run(str(folder / 'runtime-archive'))
    (folder / STORES_MARK).touch()
    assert made_by_a_run(str(folder / 'runtime-archive'))
    assert not made_by_a_run(str(Path(__file__).resolve().parent / 'runtime-archive'))
    assert all(made_by_a_run(os.environ[name]) for name in ('LUXACRIS_RUNTIME_ARCHIVE', 'LUXACRIS_SOURCE_OFFER'))


def test_the_mpv_build_is_packed_as_shipped(tmp_path):
    """The release's mpv archive is the installer's build (MPV_RELEASE) in .tools/mpv-patched, packed by
    mpv_update.py: the same build gives the same bytes; another build, or one not the player's own, stops."""
    from test_mpv_build import folder
    from test_mpv_updates import own_build, with_records

    def pinned(root):
        (root / 'installer' / 'mpv-patches').mkdir(parents=True)
        (root / 'installer' / 'mpv-patches' / 'SHA256SUMS').write_bytes(own_build(br.bi.MPV_RELEASE)['SHA256SUMS'])
    root = tmp_path / 'root'
    folder(root / '.tools' / 'mpv-patched', own_build(br.bi.MPV_RELEASE))
    pinned(root)
    br.mpv_build_zip(tmp_path / 'a.zip', '0.0.0', root)
    for path in (root / '.tools' / 'mpv-patched').rglob('*'):
        os.utime(path, (1_900_000_000, 1_900_000_000))         # a later copy of the same build
    br.mpv_build_zip(tmp_path / 'b.zip', '0.0.0', root)
    assert (tmp_path / 'a.zip').read_bytes() == (tmp_path / 'b.zip').read_bytes()
    with zipfile.ZipFile(tmp_path / 'a.zip') as z:
        assert sorted(z.namelist()) == sorted([*own_build(br.bi.MPV_RELEASE), bootstrap.OFFER])
        offer = z.read(bootstrap.OFFER).decode()
    assert '$' not in offer and br.bi.MPV_RELEASE in offer and br.bi.MPV_COMMIT in offer and '0.0.0' in offer
    assert '2. Written offer' in offer and offer.count('\r\n') == offer.count('\n')
    br.mpv_build_zip(tmp_path / 'v.zip', '1.2.3', root)
    with zipfile.ZipFile(tmp_path / 'v.zip') as z:
        assert 'releases/tag/v1.2.3' in z.read(bootstrap.OFFER).decode()
    other = tmp_path / 'other'
    folder(other / '.tools' / 'mpv-patched', own_build('20200101'))
    pinned(other)
    with pytest.raises(SystemExit, match="not the player's mpv build " + br.bi.MPV_RELEASE):
        br.mpv_build_zip(tmp_path / 'c.zip', '0.0.0', other)
    assert not (tmp_path / 'c.zip').exists()
    stock = tmp_path / 'stock'
    folder(stock / '.tools' / 'mpv-patched', {'mpv.exe': b'MZ'})
    pinned(stock)
    with pytest.raises(SystemExit, match="not the player's own build"):
        br.mpv_build_zip(tmp_path / 'd.zip', '0.0.0', stock)
    assert not (tmp_path / 'd.zip').exists()
    rebuilt = tmp_path / 'rebuilt'                      # the same build made again, not bit for bit: every checkout
    folder(rebuilt / '.tools' / 'mpv-patched',
           with_records({**own_build(br.bi.MPV_RELEASE), 'licenses/mpv/LICENSE.GPL': b'GPL, again'}, br.bi.MPV_RELEASE))
    pinned(rebuilt)                                     # of the version would refuse it
    with pytest.raises(SystemExit, match='not the ones installer/mpv-patches/SHA256SUMS lists'):
        br.mpv_build_zip(tmp_path / 'e.zip', '0.0.0', rebuilt)
    assert not (tmp_path / 'e.zip').exists()

def test_signing_and_release_share_the_version_commit_and_date(repo):
    head = br.release_input(repo)[0]
    _git(repo, 'tag', f'v{VERSION}', head)
    (repo / 'next.txt').write_text('next change')
    _commit(repo)
    with pytest.raises(SystemExit, match='another commit'):
        br.release_input(repo)
    assert br.release_input(repo, draft=True)[1] == VERSION
    _git(repo, 'tag', '-d', f'v{VERSION}')
    with pytest.raises(SystemExit, match='commit that dates'):
        br.release_input(repo)


def test_a_release_retains_the_published_feed_and_names_the_compatible_addon(repo):
    from luxacris.browser_bridge import PROTOCOL
    history = repo / 'installer/firefox-releases.json'
    older = dict(version='1.0.10',protocol=PROTOCOL,sha256='a'*64)
    latest = dict(version='1.2.0',protocol=PROTOCOL+1,sha256='b'*64)
    history.write_text(json.dumps([latest, older, dict(older,version='1.0.9')]))
    _commit(repo, amend=True)
    out = repo / 'dist/release'
    result = br.build(out, installer='none', root=repo)
    assert result['firefox']['compatible'] == older['version']
    folder = out / VERSION
    update = json.loads((folder / 'firefox-updates.json').read_bytes())['addons']['browser@luxacris.com']['updates']
    assert update == [{'version':'1.2.0','update_hash':'sha256:'+'b'*64,
                       'update_link':br.firefox_release.download('1.2.0')}]
    assert not list(folder.glob('*.xpi'))
    assert br.release_page('1.0.10') in (folder / br.NOTES).read_text(encoding='utf-8')
    assert 'Firefox add-on 1.0.10 works with this player' in (folder / br.NOTES).read_text(encoding='utf-8')
    history.write_text(json.dumps([latest]))
    _commit(repo, amend=True)
    record = br.build(out, installer='none', root=repo)['firefox']
    assert record['compatible'] is None and (folder / 'firefox-updates.json').exists()
    assert 'compatible Firefox add-on for this player is not available' in (folder / br.NOTES).read_text(encoding='utf-8')

def test_reuse_requires_the_installers_firefox_record(repo):
    head = br.release_input(repo)[0]
    _built_installer(repo, head)
    with pytest.raises(SystemExit, match='different Firefox add-on'):
        br.installer_from_build(VERSION, head, repo / 'dist', {'compatible':'1.0.2','releases':[]})
