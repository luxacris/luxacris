# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Gather a release's files into dist/release/<version>/ (docs/dev/release.md), from a clean checkout at
the commit to be tagged v<version>:

    python scripts/build_release.py                       # builds the installer too (scripts/build_installer.py)
    python scripts/build_release.py --installer reuse     # the installer dist/ holds, built from this commit
    python scripts/build_release.py --installer none      # everything but the installer
    python scripts/build_release.py --sign-command '...'  # passed to build_installer.py, as --iscc is

    python scripts/build_release.py --draft               # a trial: the CHANGELOG heading not yet dated
    python scripts/build_release.py --replace             # an earlier folder with more in it is moved aside

The files (asset_names): the installer, the extension as a zip to load unpacked (with its README.txt), the
shader pack (scripts/build_shader_pack.py), the source zip (the commit's files, the same zip the installer
carries in Source/), the player's mpv build (.tools/mpv-patched as scripts/mpv_update.py packs it: the build
scripts/bootstrap.py installs in a checkout of this version), the corresponding source of that mpv build and the
one of Qt, PySide6/shiboken6 and the PyInstaller bootloader (two zips of the kept sources: write_source_zip), each
with its .sha256, and SHA256SUMS over them; each under GitHub's limit of 2 GiB a file (GITHUB_LIMIT), or the build
stops. Beside them, not uploaded: the release's notes, RELEASE-NOTES.md (the CHANGELOG's entry for the version and
the list of files), and the record release.json (commit, version, digests, whether the installer is signed, the
offer's sources).

The written offer's sources of Qt, PySide6/shiboken6 and the PyInstaller bootloader are kept in the offer's store
for each shipped version (offer_store), checked against installer/offer-sources.json (offer_sources), uploaded in
LuxAcris-Qt-PyInstaller-Source-<version>.zip, and each release's release.json names them. A release stops when one
is missing or differs, or when its bundle ships a file under _internal/PySide6 or _internal/shiboken6 that no
archive covers (uncovered). The same holds for the sources of the mpv build and its libraries, kept in the runtime
archive, checked against installer/mpv-patches/corresponding-source.txt (mpv_sources) and uploaded with that record
in LuxAcris-mpv-<build>-Source.zip, that record only as installer/mpv-patches/SHA256SUMS pins it for the build
(mpv_record). Each source is hashed again as it is copied into its zip: one that changed since its check stops
the build. A draft with sources missing, or with Qt files no archive covers, leaves that zip out.

The same commit gives the same files, byte for byte, except the installer: PyInstaller and Inno Setup
write their build times into it, so its digest, its .sha256 and its line in SHA256SUMS differ per build.
The extension's private key is never read: the zip is for "Load unpacked", whose ID comes from the
manifest's public key, and a key file in the extension's folder stops the build.

An earlier dist/release/<version>/ loses only this script's own files. One that holds anything else, such
as validation/ (the release's results) beside a validated installer, stops the build; --replace moves it
aside whole (clear_folder). Nothing else is ever deleted.
"""
import argparse
import asyncio
import datetime
import fnmatch
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import tomllib
import zipfile

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
import build_installer as bi  # noqa: E402
import build_firefox_extension as firefox  # noqa: E402
import firefox_copy  # noqa: E402
import extension_licences  # noqa: E402
import build_shader_pack as bsp  # noqa: E402
import bootstrap  # noqa: E402
import mpv_update  # noqa: E402
from archive_runtime import archive_root  # noqa: E402

from luxacris import firefox_release
from luxacris.app_ids import RELEASES, REPOSITORY

OUT = ROOT / 'dist' / 'release'
CHANGELOG = ROOT / 'CHANGELOG.md'
EXTENSION = 'edge-extension'
EXTENSION_README = ROOT / 'installer' / 'extension-readme.txt'
# Never in the extension zip: what packs or signs an extension (a .crx's key) and any private key.
KEY_FILE, PRIVATE_KEY = bi.KEY_FILE, bi.PRIVATE_KEY
SUMS = 'SHA256SUMS'
NOTES = 'RELEASE-NOTES.md'
RECORD = 'release.json'
# Kept beside the files, never written or removed by this script (docs/dev/release.md, Where the results go).
VALIDATION = 'validation'
# What this version's release leaves out, and why; its CHANGELOG entry says so (docs/dev/release.md, Not released).
LEFT_OUT = {'Deband for ReShade': 'not in this release: it has not been tried in a real game yet'}
# The corresponding source the written offer (installer/source-offer.txt, section 2) names for Qt, PySide6 and
# shiboken6, and the PyInstaller bootloader: each archive as published (its URL, size and SHA-256), pinned in
# OFFER_SOURCES for the versions the build pins (pinned_versions), with the shipped files each covers (`shipped`,
# patterns relative to the bundle's _internal; `not_offered`: the files there under neither the GPL nor the LGPL).
# The archives are kept in the offer's store for each shipped version (offer_store), for the offer's three years,
# and never deleted; each release uploads them in its 'offer_source' zip (write_source_zip), and its release.json
# names them. A release stops when the pins are for other versions, a file is missing or differs, or the bundle
# ships a file in OFFER_SCOPE that no pattern covers; a draft lists what is wrong in its record and leaves the zip
# out (docs/dev/third-party.md, Source offer).
OFFER_SOURCES = 'installer/offer-sources.json'
OFFER_SCOPE = ('PySide6', 'shiboken6')             # folders of the bundle's _internal: the Qt and PySide6 files
# The offer's other sources: those of the player's mpv build and its libraries, every file the build's
# corresponding-source.txt names (MPV_CORRESPONDING, as the build wrote it), kept in the runtime archive's
# mpv-patched/<MPV_RELEASE>/source/ (scripts/archive_runtime.py mpv-patched; LUXACRIS_RUNTIME_ARCHIVE). A release
# stops when one is missing or differs (mpv_sources); it uploads them, with the record as committed, in its
# 'mpv_source' zip (write_source_zip), and its release.json names them. A draft with one missing leaves the zip out.
MPV_CORRESPONDING = 'installer/mpv-patches/corresponding-source.txt'
MPV_PINS = 'installer/mpv-patches/SHA256SUMS'      # the mpv build's files, its record among them
GITHUB_LIMIT = 2 * 1024 ** 3        # bytes: GitHub takes a release's files under 2 GiB only; one at or over it stops
COPY_BLOCK = 1 << 20                # bytes read at a time from a kept source (files of hundreds of MiB)


def asset_names(version, mpv=None):
    """{kind: file name} of the files a release uploads, the checksums aside (docs/dev/names.md); `mpv`: the
    mpv build's release (None: build_installer.MPV_RELEASE)."""
    build = bi.MPV_RELEASE if mpv is None else mpv
    return {'installer': f'LuxAcris-Setup-{version}-x64.exe',
            'extension': f'LuxAcris-Extension-{version}.zip',
            'firefox': firefox_release.filename(version),
            'updates': firefox.UPDATES,
            'shader_pack': f'{bsp.NAME}-{version}.zip',
            'source': f'LuxAcris-Source-{version}.zip',
            'mpv': f'LuxAcris-mpv-{build}.zip',                   # scripts/bootstrap.py mpv_archive
            'mpv_source': f'LuxAcris-mpv-{build}-Source.zip',
            'offer_source': f'LuxAcris-Qt-PyInstaller-Source-{version}.zip'}


def release_page(version):
    return f'{RELEASES}/tag/v{version}'


def sha256(path):
    return bi.sha256(path)


def offer_store(environ=None):
    """The offer's store, the kept sources of the written offer: LUXACRIS_SOURCE_OFFER (an empty value counts as
    unset), else the per-user %LOCALAPPDATA%\\LuxAcris\\source-offer, else that folder under the home folder. Keep
    it on a drive that is backed up; a lost file is fetched again from its URL in OFFER_SOURCES and checked
    against its SHA-256 there. build(store=...) and --offer-sources come first."""
    environ = os.environ if environ is None else environ
    if environ.get('LUXACRIS_SOURCE_OFFER'):
        return Path(environ['LUXACRIS_SOURCE_OFFER'])
    base = environ.get('LOCALAPPDATA')
    return (Path(base) if base else Path.home() / 'AppData' / 'Local') / 'LuxAcris' / 'source-offer'


def pinned_versions():
    """{part: version} the build ships, as OFFER_SOURCES records them: Qt and PySide6 (with shiboken6) at
    build_installer.QT_VERSION, PyInstaller at pyproject.toml's pin, both of this script's tree (ROOT). build()
    checks the manifest of its `root` against them: in a release the same tree."""
    return {'Qt': bi.QT_VERSION, 'PySide6': bi.QT_VERSION, 'PyInstaller': bi.pyinstaller_pin()}


def offer_manifest(root=ROOT):
    return json.loads((Path(root) / OFFER_SOURCES).read_text(encoding='utf-8'))


def offer_sources(manifest, store, pins=None):
    """({name: SHA-256} of the kept sources that match their pins, {name: 'missing' or 'differs'}, [why, for the
    build's stop]): the manifest's versions against the build's (a part at another version: its sources for the
    shipped version are missing), then each file in `store` against its size and SHA-256."""
    pins = pinned_versions() if pins is None else pins
    recorded = manifest.get('versions', {})
    found, wrong, why = {}, {}, []
    for part, version in pins.items():
        if recorded.get(part) != version:
            wrong[f'{part} {version}'] = 'missing'
            why.append(f'{OFFER_SOURCES} is for {part} {recorded.get(part)}, the build ships {version}')
    for name, entry in manifest['files'].items():
        path = Path(store) / name
        if not path.is_file():
            wrong[name] = 'missing'
            why.append(f'{name} is not in {store}')
        elif path.stat().st_size != entry['size'] or sha256(path) != entry['sha256']:
            wrong[name] = 'differs'
            why.append(f'{path} is not the file {OFFER_SOURCES} pins')
        else:
            found[name] = entry['sha256']
    return found, wrong, why


def mpv_record(root, commit):
    """The commit's MPV_CORRESPONDING, the record the mpv source zip carries: the build's own, the one MPV_PINS
    pins with the build the installer ships, or the build stops (a draft too: the zip would not be that build's
    source)."""
    record = commit_files(root, commit, paths={MPV_CORRESPONDING})[MPV_CORRESPONDING][1]
    pinned = bi.pinned_files(Path(root) / MPV_PINS).get(Path(MPV_CORRESPONDING).name)
    if hashlib.sha256(record).hexdigest() != pinned:
        raise SystemExit(f'{MPV_CORRESPONDING} is not the record {MPV_PINS} pins for the mpv build '
                         f'{bi.MPV_RELEASE}: put that build\'s own corresponding-source.txt there and commit '
                         '(INSTALLER.md, "The player\'s mpv build").')
    return record


def mpv_source_folder(archive=None, release=None):
    """Where the runtime archive (archive_root()) keeps the sources of the mpv build `release`
    (build_installer.MPV_RELEASE): mpv-patched/<release>/source/."""
    archive = archive_root() if archive is None else Path(archive)
    return archive / 'mpv-patched' / (bi.MPV_RELEASE if release is None else release) / 'source'


def mpv_sources(root=ROOT, archive=None, release=None):
    """({name: SHA-256} of the mpv build's kept sources, {name: 'missing' or 'differs'}, [why, for the build's
    stop]): each file `root`'s MPV_CORRESPONDING names, in the runtime archive (mpv_source_folder) under the build's
    release (build_installer.MPV_RELEASE), against the SHA-256 recorded there. A record without a file stops."""
    folder = mpv_source_folder(archive, release)
    found, wrong, why = {}, {}, []
    for number, line in enumerate((Path(root) / MPV_CORRESPONDING).read_text(encoding='utf-8').splitlines(), 1):
        if not line.strip():
            continue
        fields = line.split('  ')
        if len(fields) != 3 or not re.fullmatch(r'[0-9a-f]{64}', fields[0]):
            raise SystemExit(f'{MPV_CORRESPONDING}:{number} is not "<SHA-256>  <file>  <address>": {line!r}')
        digest, name, _url = fields
        path = folder / name
        if not path.is_file():
            wrong[name] = 'missing'
            why.append(f'{name} is not in {folder}')
        elif sha256(path) != digest:
            wrong[name] = 'differs'
            why.append(f'{path} is not the file {MPV_CORRESPONDING} records')
        else:
            found[name] = digest
    if not found and not wrong:
        raise SystemExit(f'{MPV_CORRESPONDING} names no file.')
    return found, wrong, why


def uncovered(bundle, manifest):
    """The files of the bundle's _internal/PySide6 and _internal/shiboken6 (OFFER_SCOPE) that no archive's
    `shipped` pattern and no `not_offered` pattern matches, as bundle paths (posix): a Qt module or plugin the
    freeze takes in later has no kept source until its archive is added."""
    internal = Path(bundle) / '_internal'
    patterns = [pattern for entry in manifest['files'].values() for pattern in entry['shipped']]
    patterns += list(manifest.get('not_offered', {}))
    found = []
    for folder in OFFER_SCOPE:
        for path in (internal / folder).rglob('*'):
            relative = path.relative_to(internal).as_posix()
            if path.is_file() and not any(fnmatch.fnmatchcase(relative, pattern) for pattern in patterns):
                found.append(f'_internal/{relative}')
    return sorted(found)


def app_version(root=ROOT):
    """The version, one for the app and the extension (build_installer.release_version)."""
    pyproject = tomllib.loads((root / 'pyproject.toml').read_text(encoding='utf-8'))
    manifest = json.loads((root / EXTENSION / 'manifest.json').read_text(encoding='utf-8'))
    return bi.release_version(pyproject, manifest)


def release_input(root, draft=False):
    """The clean commit and version shared by release assembly and the signing submission."""
    commit = bi.source_commit(root)
    version = app_version(root)
    heading, body = changelog_entry((root / 'CHANGELOG.md').read_text(encoding='utf-8'), version, draft)
    if not draft:
        tag = f'v{version}'
        if bi._git(root, 'tag', '--list', tag).strip():
            if bi._git(root, 'rev-list', '-1', tag, text=True).strip() != commit:
                raise SystemExit(f'{tag} belongs to another commit. Prepare the next release version before building.')
        else:
            dated_at = bi._git(root, 'log', '-1', '--format=%H', '-G^' + re.escape(heading) + '$',
                               commit, '--', 'CHANGELOG.md', text=True).strip()
            if dated_at != commit:
                raise SystemExit(f'Build at the commit that dates the CHANGELOG entry for {version}.')
    return commit, version, heading, body


def dated(heading, version):
    """Whether an entry's heading is `## <version> (YYYY-MM-DD)`, with a real date."""
    found = re.fullmatch(rf'## {re.escape(version)} \((\d{{4}}-\d{{2}}-\d{{2}})\)', heading)
    if not found:
        return False
    try:
        datetime.date.fromisoformat(found[1])
    except ValueError:
        return False
    return True


def changelog_entry(text, version, draft=False):
    """(heading, body) of the CHANGELOG's entry `## <version> ...`. A release needs the dated form,
    `## <version> (YYYY-MM-DD)`, which the release's commit writes (docs/dev/release.md, step 1); a draft
    takes any form."""
    found = re.search(rf'^## {re.escape(version)}(?: .*)?$', text, re.MULTILINE)
    if not found:
        raise SystemExit(f'CHANGELOG.md has no entry "## {version}": write it before the release.')
    heading = found.group(0).strip()
    if not draft and not dated(heading, version):
        raise SystemExit(f'CHANGELOG.md says "{heading}", not "## {version} (YYYY-MM-DD)": put the release date '
                         'there, commit, and build again (--draft builds a trial release as it is).')
    rest = text[found.end():]
    following = re.search(r'^## ', rest, re.MULTILINE)
    body = (rest[:following.start()] if following else rest).strip()
    if not body:
        raise SystemExit(f'The CHANGELOG entry "{heading}" is empty.')
    return heading, body


def is_signed(path):
    """Whether a PE file carries an Authenticode signature (its security directory is not empty)."""
    with open(path, 'rb') as file:
        head = file.read(4096)
    pe = struct.unpack_from('<I', head, 0x3C)[0]
    if head[:2] != b'MZ' or head[pe:pe + 4] != b'PE\0\0':
        raise SystemExit(f'{path} is not a Windows program.')
    optional = pe + 24
    magic = struct.unpack_from('<H', head, optional)[0]
    directories = optional + {0x10B: 96, 0x20B: 112}[magic]
    _, size = struct.unpack_from('<II', head, directories + 4 * 8)      # IMAGE_DIRECTORY_ENTRY_SECURITY
    return size > 0


commit_files = bi.commit_files     # {path: (mode, bytes)} of the commit's files


def commit_time(root, commit):
    return time.gmtime(int(bi._git(root, 'show', '-s', '--format=%ct', commit, text=True)))[:6]


def _entry(name, stamp, mode='100644', compress=zipfile.ZIP_DEFLATED):
    entry = zipfile.ZipInfo(name, stamp)
    entry.create_system = 3                      # Unix, so the mode below is read
    entry.external_attr = int(mode, 8) << 16
    entry.compress_type = compress
    return entry


def write_extension_zip(target, version, root=ROOT, commit='HEAD'):
    """The extension as the commit holds it, for "Load unpacked": <folder>/extension/... with the licence texts
    it carries in its folder (extension_licences.TEXTS) and the README (installer/extension-readme.txt) beside
    it, every entry dated by the commit. Returns the zip's entry names."""
    commit = bi._git(root, 'rev-parse', '--verify', f'{commit}^{{commit}}', text=True).strip()
    folder = Path(target).stem
    files = {f'{EXTENSION}/{k}': v for k, v in bi.extension_files(root, commit, 'chromium').items()}
    if f'{EXTENSION}/manifest.json' not in files:
        raise SystemExit(f'Commit {commit[:10]} has no {EXTENSION}/manifest.json.')
    if json.loads(files[f'{EXTENSION}/manifest.json'][1]).get('version') != version:
        raise SystemExit(f"The extension's manifest at {commit[:10]} is not version {version}.")
    clash = extension_licences.clashes(path.removeprefix(f'{EXTENSION}/') for path in files)
    if clash:
        raise SystemExit(f'The extension has files of its own at {clash}, where its licence texts go '
                         '(scripts/extension_licences.py): rename them.')
    readme_path = EXTENSION_README.relative_to(ROOT).as_posix()
    licences = commit_files(root, commit, paths={*extension_licences.TEXTS.values(), readme_path})
    readme = licences[readme_path][1].decode('utf-8').replace('$version', version)
    if '$' in readme:
        raise SystemExit(f'{EXTENSION_README.name}: a field is left: {readme[readme.index("$"):][:30]!r}')
    stamp = commit_time(root, commit)
    names = []
    Path(target).parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(target, 'w', zipfile.ZIP_DEFLATED) as archive:
        def add(name, data, mode='100644'):
            names.append(f'{folder}/{name}')
            archive.writestr(_entry(names[-1], stamp, mode), data)
        add('README.txt', readme.replace('\r\n', '\n').encode('utf-8'))
        for path, (mode, data) in sorted(files.items()):
            add('extension/' + path.removeprefix(f'{EXTENSION}/'), data, mode)
        for name, path in extension_licences.TEXTS.items():
            add('extension/' + name, licences[path][1], licences[path][0])
    return names


def write_source_zip(target, entries):
    """`target`, a zip of kept sources for the release to carry: under one folder named as the zip, every entry
    stored (the sources are compressed archives already), in name order, dated mpv_update.PACKED_AT with mode
    0o100644, so the same sources give the same bytes. `entries`: {name: bytes, or (path, the SHA-256 its check
    found)}; each file is hashed as it is copied, a block at a time, and one that differs stops the build. A build
    that stops here leaves no zip."""
    folder = Path(target).stem
    try:
        with zipfile.ZipFile(target, 'w', zipfile.ZIP_STORED) as archive:
            for name, entry in sorted(entries.items()):
                info = _entry(f'{folder}/{name}', mpv_update.PACKED_AT, compress=zipfile.ZIP_STORED)
                if isinstance(entry, bytes):
                    archive.writestr(info, entry)
                    continue
                path, checked = entry
                digest = hashlib.sha256()
                with open(path, 'rb') as source, archive.open(info, 'w') as copy:
                    while block := source.read(COPY_BLOCK):
                        digest.update(block)
                        copy.write(block)
                if digest.hexdigest() != checked:
                    raise SystemExit(f'{path} changed after the build checked it: it is not the file the release '
                                     'records. Keep the right file and build again.')
    except BaseException:
        Path(target).unlink(missing_ok=True)
        raise


def write_checksum(path):
    """<file>.sha256 beside it, as the user pages say: '<digest>  <name>'."""
    digest = sha256(path)
    Path(f'{path}.sha256').write_text(f'{digest}  {Path(path).name}\n', encoding='ascii', newline='\n')
    return digest


def write_sums(folder, digests):
    """SHA256SUMS: one line per uploaded file, by name, as sha256sum writes and checks them."""
    text = ''.join(f'{digests[name]}  {name}\n' for name in sorted(digests))
    (folder / SUMS).write_text(text, encoding='ascii', newline='\n')
    return text


def notes_text(version, body, files, signed, draft=False, undated=False, firefox_record=None):
    """RELEASE-NOTES.md: the release's description on GitHub. A draft's first line says it is not one to
    publish, and that the CHANGELOG entry is not dated yet only when that is so (`undated`)."""
    names = asset_names(version)
    what = {'installer': 'The installer: both players, for Windows 10 and 11 (x64).',
            'extension': 'The browser extension, to load unpacked; the installer holds it too. Its README.txt '
                         'says how.',
            'firefox': 'The Mozilla-signed add-on for Firefox on Windows. Open it from about:addons.',
            'updates': 'Firefox checks this file for add-on updates.',
            'shader_pack': 'Shaders for other mpv players, with a sample mpv.conf.',
            'source': 'The source code of this version; the installer carries the same zip.',
            'mpv': "The player's mpv build the installer holds, for a checkout of the source (scripts/bootstrap.py). "
                   "It carries its written source offer (SOURCE-OFFER.txt) and corresponding-source.txt.",
            'mpv_source': "The complete corresponding source of the player's mpv build: the files its "
                          'corresponding-source.txt names (mpv, libplacebo, FFmpeg, libbluray with libudfread, '
                          'libdvdread, and the MSYS2 source packages of its other libraries), with that file. Its '
                          'changes and build scripts are in the source zip (installer/mpv-patches).',
            'offer_source': 'The corresponding source of Qt, PySide6 with shiboken6 and the PyInstaller bootloader '
                            'the installer ships, each archive as its project publishes it.'}
    rows = [f'| `{names[kind]}` | {what[kind]} |' for kind in names if names[kind] in files]
    lines = [body, '', '## Files', '', '| File | What it is |', '|---|---|',
             *rows, f'| `{SUMS}` | The SHA-256 checksum of each file above. |', '',
             'Each file also has its checksum in a `.sha256` file. To check a download, run '
             '`Get-FileHash <file>` in PowerShell and compare the hash with its line in `SHA256SUMS`.']
    if draft:
        why = 'the CHANGELOG entry is not dated yet.' if undated else 'a trial build (--draft).'
        lines[:0] = [f'**Draft, not for publishing:** {why}', '']
    if signed is False:
        lines += ['', 'The installer is not signed. Windows may warn about an unknown publisher or an uncommon '
                      'download: download it only from this page and compare its checksum.']
    firefox_note = firefox_release.notice(firefox_record or {})
    if not (firefox_record or {}).get('compatible'):
        firefox_note = 'You can enable the Firefox connection in Setup. ' + firefox_note
    lines += ['', firefox_note]
    return '\n'.join(lines) + '\n'


def verify_firefox_signature(path, version, program=None):
    """Ask desktop Firefox (`program`, the Firefox to start: by default a copy of the installed one that cannot update
    itself, firefox_copy) to verify the XPI against its production signing roots without installing it."""
    expression = f'''(async () => {{
          const {{AddonManager}} = ChromeUtils.importESModule("resource://gre/modules/AddonManager.sys.mjs");
          const file = Cc["@mozilla.org/file/local;1"].createInstance(Ci.nsIFile);
          file.initWithPath({json.dumps(str(path.resolve()))});
          const install = await AddonManager.getInstallForFile(file);
          return install?.error === 0 && install.addon?.id === {json.dumps(firefox.FIREFOX_ADDON_ID)}
            && install.addon.version === {json.dumps(version)}
            && install.addon.signedState === AddonManager.SIGNEDSTATE_SIGNED;
        }})()'''
    result = asyncio.run(firefox_signature_result(expression, program))
    if result.get('type') == 'exception':
        raise RuntimeError(f"Firefox signature check failed: {result['exceptionDetails']['text']}")
    if result.get('result', {}).get('value') is not True:
        raise ValueError(f'Firefox could not verify the production signature, ID and version of {path.name}')


async def firefox_signature_result(expression, program=None):
    """Run the signature query in a fresh headless Firefox profile through its loopback WebDriver endpoint."""
    from websockets.asyncio.client import connect
    # never the installed Firefox itself: it would apply an update it has staged and start again on the desktop
    exe = program or firefox_copy.own(ROOT)
    if not exe:
        raise FileNotFoundError('Desktop Firefox is needed to verify the signed XPI: install it (the check starts a '
                                'copy of it that cannot update itself, made in .tools/firefox).')
    with tempfile.TemporaryDirectory(prefix='firefox-signature-') as profile:
        prefs = {'xpinstall.signatures.required': True, 'xpinstall.signatures.dev-root': False,
                 'browser.aboutwelcome.enabled': False, 'browser.shell.checkDefaultBrowser': False,
                 'browser.cache.disk.enable': False,
                 'media.volume_scale': '0.0', 'datareporting.policy.dataSubmissionEnabled': False,
                 'app.update.disabledForTesting': True, 'extensions.update.enabled': False}
        (Path(profile) / 'user.js').write_text(''.join(f'user_pref("{k}", {json.dumps(v)});\n'
                                                      for k, v in prefs.items()), encoding='utf-8')
        process = await asyncio.create_subprocess_exec(
            exe, '--headless', '--no-remote', '--profile', profile, '--remote-debugging-port', '0', 'about:blank',
            env={**os.environ, 'MOZ_REMOTE_ALLOW_SYSTEM_ACCESS': '1', 'MOZ_CRASHREPORTER_DISABLE': '1'},
            creationflags=subprocess.CREATE_NO_WINDOW, stdout=asyncio.subprocess.PIPE, stderr=subprocess.STDOUT)
        try:
            async with asyncio.timeout(45):
                while line := await process.stdout.readline():
                    endpoint = re.search(rb'WebDriver BiDi listening on (ws://127\.0\.0\.1:\d+)', line)
                    if endpoint:
                        break
                else:
                    raise RuntimeError('Firefox closed before it could check the add-on')
                async with connect(endpoint[1].decode() + '/session', proxy=None) as ws:
                    async def call(method, **params):
                        await ws.send(json.dumps({'id': 1, 'method': method, 'params': params}))
                        reply = json.loads(await ws.recv())
                        if reply.get('type') != 'success':
                            raise RuntimeError(f"Firefox {method}: {reply}")
                        return reply['result']
                    await call('session.new', capabilities={})
                    tree = await call('browsingContext.getTree', **{'moz:scope': 'chrome'})
                    result = await call('script.evaluate', expression=expression, awaitPromise=True,
                                        target={'context': tree['contexts'][0]['context']})
                    await call('browser.close')
                    await process.wait()
                    return result
        finally:
            if process.returncode is None:
                subprocess.run(['taskkill', '/F', '/T', '/PID', str(process.pid)], capture_output=True,
                               creationflags=subprocess.CREATE_NO_WINDOW)
            await process.wait()


def write_firefox_release(root, commit, version, folder, names):
    """Include the returned bytes only when Firefox trusts them and the submitted files match this commit. Mozilla
    adds its signature (META-INF/) and writes manifest.json again in its own layout: the manifest is compared with
    its layout and key order set aside, every other file byte for byte."""
    def content(archive, name):
        data = archive.read(name)
        return json.dumps(json.loads(data), sort_keys=True) if name == 'manifest.json' else data

    supplied = root / 'dist' / 'firefox-signed' / names['firefox']
    digest = None
    if supplied.exists():
        with tempfile.TemporaryDirectory() as work:
            work = Path(work)
            signed = work / names['firefox']
            shutil.copyfile(supplied, signed)
            verify_firefox_signature(signed, version)
            expected, _ = firefox.submission(root, commit, version, work)
            with zipfile.ZipFile(signed) as received, zipfile.ZipFile(expected) as built:
                files = [p for p in received.namelist() if not p.startswith('META-INF/') and not p.endswith('/')]
                if sorted(files) != sorted(built.namelist()) or any(content(received, p) != content(built, p)
                                                                    for p in files):
                    raise ValueError('The signed Firefox add-on differs from the submission built from this commit')
            digest = sha256(signed)
            shutil.copyfile(signed, folder / signed.name)
    record = bi.firefox_record(root, version, digest)
    if not record['releases']:
        return record
    latest = record['releases'][-1]
    update = {'version': latest['version'], 'update_link': firefox_release.download(latest['version']),
              'update_hash': 'sha256:' + latest['sha256']}
    manifest = {'addons': {firefox.FIREFOX_ADDON_ID: {'updates': [update]}}}
    (folder / names['updates']).write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8', newline='\n')
    return record


def installer_from_build(version, commit, dist=ROOT / 'dist', firefox_record=None):
    """The installer dist/ holds, when the last build made it from `commit` (its bundle's build-info.json)
    and it is complete (its .sha256 matches); else the build stops."""
    setup = dist / asset_names(version)['installer']
    info_path = dist / 'bundle' / 'LuxAcris' / 'build-info.json'
    if not setup.is_file() or not info_path.is_file():
        raise SystemExit(f'No installer {setup.name} with its bundle in {dist}: build it (--installer build).')
    info = json.loads(info_path.read_text(encoding='utf-8'))
    if info.get('version') != version or info.get('source_commit') != commit:
        raise SystemExit(f"{setup.name} was built from {str(info.get('source_commit'))[:10]} "
                         f"(version {info.get('version')}), not {commit[:10]}: build it again.")
    if firefox_record is not None and info.get('firefox', {'releases': [], 'compatible': None}) != firefox_record:
        raise SystemExit('The installer names a different Firefox add-on. Build the installer again.')
    if setup.stat().st_mtime < info_path.stat().st_mtime:
        raise SystemExit(f'{setup.name} is older than its bundle: the last build did not finish; build it again.')
    checksum = setup.with_suffix('.exe.sha256')
    if not checksum.is_file() or checksum.read_text(encoding='ascii').split()[0] != sha256(setup):
        raise SystemExit(f'{setup.name} does not match {checksum.name}: build it again.')
    if info.get('source_offer_unfilled'):
        raise SystemExit(f"The installer's source offer has fields to fill in: {info['source_offer_unfilled']}.")
    return setup, info_path.parent / bi.SOURCE_ARCHIVE


def build_installer(firefox_record, iscc=None, sign_command=None):
    command = [sys.executable, str(ROOT / 'scripts' / 'build_installer.py')]
    if iscc:
        command += ['--iscc', str(iscc)]
    if sign_command:
        command += ['--sign-command', sign_command]
    with tempfile.TemporaryDirectory() as work:
        record = Path(work) / 'firefox.json'
        record.write_text(json.dumps(firefox_record), encoding='utf-8')
        subprocess.run([*command, '--firefox-record', str(record)], cwd=ROOT, check=True)


def own_files(version):
    """The names this script writes in dist/release/<version>/."""
    assets = asset_names(version).values()
    return {*assets, *(f'{name}.sha256' for name in assets), SUMS, NOTES, RECORD}


def clear_folder(folder, version, replace=False):
    """Make room for a build in `folder`: this script's own files are removed, nothing else. A folder that
    holds anything else (VALIDATION, a file or folder of someone's) is refused; with `replace` it is moved
    aside whole, to <version>.replaced-<time>, and nothing in it is deleted. Returns where it went, or None."""
    if not folder.exists():
        return None
    entries = sorted(path.name for path in folder.iterdir())
    other = [name for name in entries if name not in own_files(version) or not (folder / name).is_file()]
    if not other:
        for name in entries:
            (folder / name).unlink()
        return None
    if not replace:
        raise SystemExit(f'{folder} holds more than this script writes ({other[:5]}; {VALIDATION}/ holds a '
                         "release's results): keep it, or pass --replace to move the folder aside whole.")
    aside = folder.with_name(f'{folder.name}.replaced-{time.strftime("%Y%m%d-%H%M%S")}')
    if aside.exists():
        raise SystemExit(f'{aside} exists: build again in a second.')
    folder.rename(aside)
    return aside


MPV_OFFER = ROOT / 'installer' / 'mpv-source-offer.txt'     # the mpv archive's own written offer


def mpv_offer_text(version):
    """installer/mpv-source-offer.txt for `version` and the build the installer ships; stops on a field left."""
    text = (MPV_OFFER.read_text(encoding='utf-8').replace('$version', version)
            .replace('$mpv_release', bi.MPV_RELEASE).replace('$mpv_commit', bi.MPV_COMMIT))
    if '$' in text:
        raise SystemExit(f'{MPV_OFFER.name}: a field is left: {text[text.index("$"):][:30]!r}')
    return text


def mpv_build_zip(out, version, root=ROOT):
    """The player's mpv build the installer ships (`root`'s .tools/mpv-patched, build_installer.MPV_RELEASE) as
    `out`, the archive mpv_update.py packs, with its written offer for `version` (bootstrap.OFFER, which neither
    a checkout nor the players install); it stops on another build or one that is not the player's own."""
    folder = Path(root) / '.tools' / 'mpv-patched'
    problem = bootstrap.mpv_problem(folder, bi.MPV_RELEASE, Path(root) / 'installer' / 'mpv-patches' / 'SHA256SUMS')
    if problem:     # the release ships the exact build this version pins
        raise SystemExit(f".tools/mpv-patched is not the player's mpv build {bi.MPV_RELEASE} the installer ships "
                         f'({problem}): put that build there (INSTALLER.md, "The player\'s mpv build").')
    mpv_update.pack(folder, out)
    with zipfile.ZipFile(out, 'a', zipfile.ZIP_DEFLATED) as archive:     # the object code with its offer
        entry = zipfile.ZipInfo(bootstrap.OFFER, date_time=mpv_update.PACKED_AT)
        entry.create_system, entry.external_attr = 3, 0o100644 << 16
        entry.compress_type = zipfile.ZIP_DEFLATED
        archive.writestr(entry, mpv_offer_text(version).replace('\r\n', '\n').replace('\n', '\r\n'))


def shader_pack(root, out, version):
    """The shader pack of `root`'s tree, made by its own scripts/build_shader_pack.py; the zip's path."""
    subprocess.run([sys.executable, str(Path(root) / 'scripts' / 'build_shader_pack.py'), '--out', str(out),
                    '--version', version], cwd=root, check=True, stdout=subprocess.DEVNULL)
    return Path(out) / f'{bsp.NAME}-{version}.zip'


def build(out=OUT, installer='build', iscc=None, sign_command=None, draft=False, root=ROOT, replace=False,
          store=None):
    """Write dist/release/<version>/ and return the record (release.json's content)."""
    commit, version, heading, body = release_input(root, draft)
    store = offer_store() if store is None else Path(store)
    manifest = offer_manifest(root)
    kept, missing, why = offer_sources(manifest, store)
    if missing and not draft:
        raise SystemExit("The written offer's sources are not kept for this release: " + '; '.join(why)
                         + f'. Keep each file {OFFER_SOURCES} names in {store} (docs/dev/release.md, step 2).')
    mpv_kept, mpv_missing, mpv_why = mpv_sources(root)
    corresponding = mpv_record(root, commit)
    if mpv_missing and not draft:
        raise SystemExit("The sources of the mpv build the written offer promises are not kept for this release: "
                         + '; '.join(mpv_why[:5]) + f' ({len(mpv_why)} files). Archive the build with its source '
                         '(scripts/archive_runtime.py mpv-patched; INSTALLER.md, "The player\'s mpv build").')
    names = asset_names(version)
    folder = Path(out) / version
    aside = clear_folder(folder, version, replace)
    if aside is not None:
        print(f'The earlier {folder.name} folder is kept as {aside}.')
    folder.mkdir(parents=True, exist_ok=True)
    bundle_source = None
    signed = None
    outside = []
    firefox_record = write_firefox_release(root, commit, version, folder, names)
    if installer == 'build':
        build_installer(firefox_record, iscc, sign_command)
    if installer in ('build', 'reuse'):
        setup, bundle_source = installer_from_build(version, commit, root / 'dist', firefox_record)
        outside = uncovered(root / 'dist' / 'bundle' / 'LuxAcris', manifest)
        if outside and not draft:
            raise SystemExit(f'The installer ships Qt or PySide6 files no source in {OFFER_SOURCES} covers: '
                             f'{outside}. Keep the archive of their module and name them in its "shipped".')
        shutil.copyfile(setup, folder / names['installer'])
        signed = is_signed(folder / names['installer'])
    bi.write_source_archive(folder / names['source'], root, commit)
    if bundle_source is not None and sha256(bundle_source) != sha256(folder / names['source']):
        raise SystemExit(f"The installer's {bi.SOURCE_ARCHIVE} is not the commit's source zip: build it again.")
    write_extension_zip(folder / names['extension'], version, root, commit)
    mpv_build_zip(folder / names['mpv'], version, root)
    if not mpv_missing:                 # each zip only whole: a draft's record lists what is missing
        kept_folder = mpv_source_folder()
        write_source_zip(folder / names['mpv_source'], {
            Path(MPV_CORRESPONDING).name: corresponding,
            **{name: (kept_folder / name, digest) for name, digest in mpv_kept.items()}})
    if not missing and not outside:     # or what is uncovered
        write_source_zip(folder / names['offer_source'],
                         {name: (store / name, digest) for name, digest in kept.items()})
    with tempfile.TemporaryDirectory(prefix='luxacris-release-') as work:
        shutil.copyfile(shader_pack(root, work, version), folder / names['shader_pack'])
    if bi.source_commit(root) != commit:                   # nothing may change the tree meanwhile
        raise SystemExit('The working tree changed during the build; build again.')
    uploaded = [name for name in names.values() if (folder / name).is_file()]
    large = [f'{name} ({size} bytes)' for name in uploaded if (size := (folder / name).stat().st_size) >= GITHUB_LIMIT]
    if large:                                              # a draft too: no such file can be published
        raise SystemExit(f'GitHub takes no release file of {GITHUB_LIMIT} bytes (2 GiB) or more: '
                         f"{', '.join(large)}.")
    digests = {name: write_checksum(folder / name) for name in uploaded}
    write_sums(folder, digests)
    notes = notes_text(version, body, digests, signed, draft, undated=not dated(heading, version), firefox_record=firefox_record)
    (folder / NOTES).write_text(notes, encoding='utf-8', newline='\n')
    record = dict(version=version, tag=f'v{version}', commit=commit, page=release_page(version), draft=draft,
                  installer=installer, signed=signed, firefox=firefox_record, files=digests, offer_sources=kept, mpv_sources=mpv_kept)
    if missing:
        record['offer_sources_missing'] = missing
    if mpv_missing:
        record['mpv_sources_missing'] = mpv_missing
    if outside:
        record['offer_sources_uncovered'] = outside
    (folder / RECORD).write_text(json.dumps(record, indent=2) + '\n', encoding='utf-8', newline='\n')
    return record


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--out', type=Path, default=OUT)
    ap.add_argument('--installer', choices=('build', 'reuse', 'none'), default='build',
                    help='build it (default), reuse the one dist/ holds from this commit, or leave it out')
    ap.add_argument('--iscc', type=Path, help="Inno Setup's ISCC.exe (build_installer.py's default otherwise)")
    ap.add_argument('--sign-command', help='passed to build_installer.py (INSTALLER.md, Build)')
    ap.add_argument('--draft', action='store_true', help='a trial build: any form of the CHANGELOG heading')
    ap.add_argument('--replace', action='store_true',
                    help='move an earlier folder that holds more than this script writes aside (nothing is deleted)')
    ap.add_argument('--offer-sources', type=Path,
                    help=f"the offer's store, the folder that keeps the written offer's sources ({OFFER_SOURCES}; "
                         'default: LUXACRIS_SOURCE_OFFER, else %%LOCALAPPDATA%%\\LuxAcris\\source-offer)')
    a = ap.parse_args(argv)
    record = build(a.out, a.installer, a.iscc, a.sign_command, a.draft, replace=a.replace, store=a.offer_sources)
    folder = Path(a.out) / record['version']
    print(f"{folder}: version {record['version']}, commit {record['commit'][:10]}"
          f"{', DRAFT' if record['draft'] else ''}")
    for name, digest in sorted(record['files'].items()):
        print(f'  {digest}  {name}')
    print(next_step(record))


def next_step(record):
    """What the build is good for: the release's next steps, or why it is not one to upload or tag."""
    why = [text for flag, text in ((record['draft'], 'a draft (--draft)'),
                                   (record['installer'] == 'none', 'no installer (--installer none)'),
                                   (record.get('offer_sources_missing'),
                                    "the written offer's sources not all kept"),
                                   (record.get('mpv_sources_missing'), "the mpv build's sources not all kept"),
                                   (record.get('offer_sources_uncovered'),
                                    "Qt or PySide6 files without a kept source")) if flag]
    if why:
        return (f"Not a release: {' and '.join(why)}. Do not upload or tag it: it is good for checking the files "
                'and the notes only.')
    unsigned = '' if record['signed'] else ' The installer is not signed (INSTALLER.md, Build: --sign-command).'
    return f"Next: docs/dev/release.md, from step 4; tag v{record['version']} at {record['commit'][:10]}.{unsigned}"


if __name__ == '__main__':
    main()
