# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The licence texts and the corresponding source of the player's mpv build (build-mpv.sh's last step).

    python collect-sources.py --out OUT --sources DIR --pacman-db DIR --licenses DIR --src DIR [--release NAME FILE URL]...

Reads OUT/msys2-packages.txt (each DLL: built here, or its MSYS2 package and version; "static": a
package whose code is in the build without a DLL of its own) and writes:
- OUT/licenses/<name>/: each of those MSYS2 packages' licence texts, from the MSYS2 install's
  share/licenses/<name>; for a package without them there, the licence files at the top of the
  upstream source inside its MSYS2 source package; FFmpeg's, libplacebo's and libbluray's (with those
  of the code they compile in from their submodules), libdvdread's and mpv's from their trees.
- DIR (--sources): every source package and source archive the build ships binaries of, downloaded
  once: MSYS2's source packages (https://repo.msys2.org/mingw/sources/, by the package's base name and
  version, as pacman's local database records them) and the archives of mpv, libplacebo (and the
  submodules it pins), FFmpeg (GitHub's) and libbluray (and its libudfread; VideoLAN's GitLab) at the
  build's commits (mpv's and libplacebo's before the build's patches, which are in installer/mpv-patches),
  and each release archive a tree was unpacked from (--release: libdvdread's, which
  build-mpv.sh fetched and checked).
- OUT/corresponding-source.txt: each of those files with its SHA-256 and the URL it came from (the
  GPL written offer points to them; scripts/archive_runtime.py mpv-patched keeps a copy in the runtime
  archive).

A shipped package whose licence text cannot be found stops the build. Only the standard library: the
MSYS2 UCRT64 Python runs it; zstd (MSYS2's) unpacks the source packages.
"""
import argparse
import hashlib
import io
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

MIRROR = 'https://repo.msys2.org/mingw/sources/'
PREFIX = 'mingw-w64-ucrt-x86_64-'
LICENCE = re.compile(r'(?i)^(copying|licen[cs]e|copyright|notice|unlicense)([._-][^/]*)?$')
ARCHIVES = ('.tar.gz', '.tgz', '.tar.xz', '.txz', '.tar.bz2', '.tbz2', '.tar.zst', '.tar', '.zip')
# The build's own sources: the forge's archive of each tree at the commit build-mpv.sh checked out
# (GitHub's, or VideoLAN's GitLab for libbluray), and of the submodules the trees with them pin.
TREES = {'mpv': 'https://github.com/mpv-player/mpv', 'libplacebo': 'https://github.com/haasn/libplacebo',
         'ffmpeg': 'https://github.com/FFmpeg/FFmpeg', 'libbluray': 'https://code.videolan.org/videolan/libbluray'}
SUBMODULES = ('libplacebo', 'libbluray')
# The trees build-mpv.sh commits patches on (installer/mpv-patches): their source is the upstream commit before them
PATCHED = ('mpv', 'libplacebo', 'ffmpeg')
FORGES = ('https://github.com/', 'https://code.videolan.org/')
# libplacebo compiles in code from three of its submodules (fast_float's header-only parser, glad's
# loaders, the Vulkan headers); jinja and markupsafe only generate code while it builds. libbluray
# compiles in libudfread (contrib/libudfread). Written flat: 3rdparty/fast_float/LICENSE-MIT as
# fast_float-LICENSE-MIT, contrib/libudfread/COPYING as libudfread-COPYING.
OWN_LICENCES = {'ffmpeg': ('LICENSE.md', 'COPYING.GPLv2', 'COPYING.GPLv3', 'COPYING.LGPLv2.1', 'COPYING.LGPLv3'),
                'libplacebo': ('LICENSE', '3rdparty/fast_float/LICENSE-APACHE', '3rdparty/fast_float/LICENSE-BOOST',
                               '3rdparty/fast_float/LICENSE-MIT', '3rdparty/glad/LICENSE',
                               '3rdparty/Vulkan-Headers/LICENSE.md', '3rdparty/Vulkan-Headers/LICENSES/Apache-2.0.txt',
                               '3rdparty/Vulkan-Headers/LICENSES/MIT.txt'),
                'mpv': ('Copyright', 'LICENSE.GPL', 'LICENSE.LGPL'),
                'libbluray': ('COPYING', 'contrib/libudfread/COPYING'),
                'libdvdread': ('COPYING',)}


def sha256(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as stream:
        for block in iter(lambda: stream.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


def fetch(url, target):
    """Download url to target once (a finished download is kept and reused)."""
    if target.is_file():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + '.part')
    request = urllib.request.Request(url, headers={'User-Agent': 'luxacris-mpv-build'})
    with urllib.request.urlopen(request, timeout=300) as response, open(part, 'wb') as stream:
        shutil.copyfileobj(response, stream)
    part.replace(target)


def packages(lock):
    """{package: version} of the MSYS2 packages whose DLLs or code ship (msys2-packages.txt)."""
    found = {}
    for line in lock.read_text(encoding='utf-8').splitlines():
        fields = line.split()
        if len(fields) >= 3 and fields[1].startswith(PREFIX):
            found[fields[1]] = fields[2]
    return found


def base_name(db, package, version):
    """The package's base (its source package's name) from pacman's local database."""
    lines = (db / f'{package}-{version}' / 'desc').read_text(encoding='utf-8').splitlines()
    return lines[lines.index('%BASE%') + 1]


def unzstd(data):
    return subprocess.run(['zstd', '-dcq'], input=data, stdout=subprocess.PIPE, check=True).stdout


def source_members(path):
    """[(name, bytes)] of a .src.tar.zst's files."""
    with tarfile.open(fileobj=io.BytesIO(unzstd(path.read_bytes())), mode='r:') as tar:
        return [(m.name, tar.extractfile(m).read()) for m in tar if m.isfile()]


def top_licences(names_and_data):
    """{file: bytes} of the licence files at the top of an unpacked tree: '<top>/<LICENCE>'."""
    return {name.split('/')[1]: data for name, data in names_and_data
            if name.count('/') == 1 and LICENCE.match(name.split('/')[1])}


def archive_licences(name, data):
    """The licence files at the top of an upstream archive inside a source package."""
    if name.endswith('.zip'):
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return top_licences((n, archive.read(n)) for n in archive.namelist() if not n.endswith('/'))
    if name.endswith('.tar.zst'):
        data = unzstd(data)
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:*') as tar:
        return top_licences((m.name.lstrip('./'), tar.extractfile(m).read()) for m in tar if m.isfile())


def git_licences(members, pkgbuild):
    """The licence files of a VCS source (a bare clone in the source package) at the commit the
    PKGBUILD names (#commit=, or _commit=)."""
    commit = re.search(r'#commit=([0-9a-f]{7,40})', pkgbuild) or re.search(
        r'''^_commit=['"]?([0-9a-f]{7,40})''', pkgbuild, re.M)
    if not commit:
        return {}
    repos = sorted({name.split('/')[1] for name, _ in members if name.count('/') >= 3 and '/objects/' in name})
    for repo in repos:
        with tempfile.TemporaryDirectory() as tmp:
            for name, data in members:
                parts = name.split('/')
                if len(parts) > 2 and parts[1] == repo:
                    target = Path(tmp, *parts[2:])
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(data)
            for empty in ('refs/heads', 'refs/tags'):      # a tar keeps no empty folders; git needs them
                Path(tmp, empty).mkdir(parents=True, exist_ok=True)
            git = ['git', f'--git-dir={tmp}']
            listing = subprocess.run(git + ['ls-tree', '--name-only', commit.group(1)],
                                     capture_output=True, text=True)
            if listing.returncode:
                continue
            return {name: subprocess.run(git + ['show', f'{commit.group(1)}:{name}'], capture_output=True,
                                         check=True).stdout
                    for name in listing.stdout.split() if LICENCE.match(name)}
    return {}


def from_source_package(path):
    """{file: bytes}: the licence files of the upstream source in an MSYS2 source package."""
    members = source_members(path)
    found = top_licences(members)          # licence files kept beside the PKGBUILD
    for name, data in members:
        if name.count('/') == 1 and name.endswith(ARCHIVES):
            found.update(archive_licences(name, data))
    if not found:
        pkgbuild = next((data.decode('utf-8', 'replace') for name, data in members
                         if name.endswith('/PKGBUILD')), '')
        found = git_licences(members, pkgbuild)
    return found


def write_licences(target, files):
    target.mkdir(parents=True, exist_ok=True)
    for name, data in sorted(files.items()):
        (target / name).write_bytes(data)


def archive_url(url, commit):
    """The forge's .tar.gz of a repository at a commit: GitHub's, or a GitLab's (VideoLAN's)."""
    if url.startswith('https://github.com/'):
        return f'{url}/archive/{commit}.tar.gz'
    return f'{url}/-/archive/{commit}/{url.rsplit("/", 1)[1]}-{commit}.tar.gz'


def flat(name):
    """A licence file's name in licenses/<tree>/: a submodule's with its folder, without the parent."""
    for parent in ('3rdparty/', 'contrib/'):
        name = name.removeprefix(parent)
    return name.replace('/', '-')


def own_archives(src):
    """[(file name, url)]: the archives of the build's four trees and of libplacebo's and libbluray's
    submodules."""
    found = []
    for name, url in TREES.items():
        commit = subprocess.run(['git', '-C', str(src / name), 'rev-parse', 'HEAD'], capture_output=True,
                                text=True, check=True).stdout.strip()
        if name in PATCHED:      # the build commits its patches: the offer's source is the commit before them
            r = subprocess.run(['git', '-C', str(src / name), 'rev-parse', '-q', '--verify', 'refs/luxacris/upstream'],
                               capture_output=True, text=True)
            if r.returncode:
                raise SystemExit(f'{src / name} has no refs/luxacris/upstream: run a full build first '
                                 '(build-mpv.sh), then collect again.')
            commit = r.stdout.strip()
        found.append((f'{name}-{commit}.tar.gz', archive_url(url, commit)))
    for tree in SUBMODULES:
        status = subprocess.run(['git', '-C', str(src / tree), 'submodule', 'status'], capture_output=True,
                                text=True, check=True).stdout
        for line in status.splitlines():
            commit, path = line.strip().lstrip('+-U').split()[:2]
            url = subprocess.run(['git', '-C', str(src / tree), 'config', '-f', '.gitmodules',
                                  f'submodule.{path}.url'], capture_output=True, text=True, check=True).stdout.strip()
            url = url[:-4] if url.endswith('.git') else url
            if not url.startswith(FORGES):
                raise SystemExit(f"{tree}'s submodule {path} is not on GitHub or VideoLAN's GitLab ({url}): "
                                 'add its forge to FORGES and archive_url')
            found.append((f'{tree}-{path.replace("/", "-")}-{commit}.tar.gz', archive_url(url, commit)))
    return found


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--sources', type=Path, required=True)
    parser.add_argument('--pacman-db', type=Path, required=True, help="pacman's local database (var/lib/pacman/local)")
    parser.add_argument('--licenses', type=Path, required=True, help="the MSYS2 install's share/licenses")
    parser.add_argument('--src', type=Path, required=True,
                        help="the build's source trees (mpv, libplacebo, ffmpeg, libbluray, libdvdread)")
    parser.add_argument('--release', nargs=3, action='append', default=[], metavar=('NAME', 'FILE', 'URL'),
                        help='a tree unpacked from a release archive: FILE (in --sources) and the URL it came from')
    args = parser.parse_args(argv)
    licences = args.out / 'licenses'
    if licences.exists():
        shutil.rmtree(licences)
    record = {}      # file name: (SHA-256, URL); packages of one base (libgcc, libstdc++, ...) share a file
    missing = []
    for package, version in sorted(packages(args.out / 'msys2-packages.txt').items()):
        base = base_name(args.pacman_db, package, version)
        name = f'{base}-{version}.src.tar.zst'
        url = MIRROR + name
        fetch(url, args.sources / name)
        record[name] = (sha256(args.sources / name), url)
        short = package[len(PREFIX):]
        installed = args.licenses / short
        if installed.is_dir() and any(installed.iterdir()):
            shutil.copytree(installed, licences / short)
            continue
        files = from_source_package(args.sources / name)
        if files:
            write_licences(licences / short, files)
        else:
            missing.append(f'{package} {version} ({name})')
    for tree, names in OWN_LICENCES.items():
        write_licences(licences / tree, {flat(n): (args.src / tree / n).read_bytes() for n in names})
    for name, url in own_archives(args.src):
        fetch(url, args.sources / name)
        record[name] = (sha256(args.sources / name), url)
    for _tree, name, url in args.release:
        fetch(url, args.sources / name)
        record[name] = (sha256(args.sources / name), url)
    if missing:
        raise SystemExit('no licence text found for: ' + '; '.join(missing))
    (args.out / 'corresponding-source.txt').write_text(
        ''.join(f'{digest}  {name}  {url}\n' for name, (digest, url) in sorted(record.items())),
        encoding='utf-8', newline='\n')
    print(f'{len(record)} source files in {args.sources}; licence texts of '
          f'{sum(1 for _ in licences.iterdir())} parts in {licences}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
