# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Archive an installed runtime (Deno, the player's mpv build), with SHA-256 digests.

    python scripts/io_guard.py archive-deno -- python scripts/archive_runtime.py deno

A runtime pinned by its release (Deno) is archived when it is pinned:
the release archive exactly as downloaded (`.tools/downloads/<name>`, checked against the digest
in `.tools/<runtime>/luxacris-install.json`) and the installed folder `.tools/<runtime>`, copied to
`<archive>/<runtime>/<release>/` with `manifest.json` (every file's size and
SHA-256, the provenance record) and `SHA256SUMS` (for `sha256sum -c`).

    python scripts/io_guard.py archive-mpv-patched -- python scripts/archive_runtime.py mpv-patched

The player's own mpv build (installer/mpv-patches/build-mpv.sh, INSTALLER.md "The player's mpv
build") has no release archive: its folder `.tools/mpv-patched` goes to `installed/`, and its
corresponding source to `source/`: every file its `corresponding-source.txt` names (the MSYS2 source
packages of the shipped DLLs, GitHub's archives of mpv, libplacebo and FFmpeg, VideoLAN's GitLab's of
libbluray and libudfread), from the build's
`.tools/mpv-build/sources`, each checked against the digest recorded there, the patches and build
scripts of `installer/mpv-patches` (`source/installer/mpv-patches/`), and the check build-mpv.sh runs as
`python -m luxacris.mpv_build` (`source/luxacris/mpv_build.py`, with the package's `__init__.py`): the
repository's layout, so `source/` is build-mpv.sh's repository root there. MSYS2, GitHub and VideoLAN's GitLab do not keep them for the
written offer's three years; this copy does.

It never deletes or overwrites: a file already in the archive must have the same digest, otherwise
it stops. Running it again verifies the archive against the sources. Run it under io_guard.py (low
disk priority).
"""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import sys
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from luxacris import atomic_file  # noqa: E402


def archive_root(environ=None):
    """The runtime archive: LUXACRIS_RUNTIME_ARCHIVE, else the per-user %LOCALAPPDATA%\\LuxAcris\\runtime-archive.
    Keep it on a drive that is backed up: its builds cannot be downloaded again."""
    environ = os.environ if environ is None else environ
    if environ.get('LUXACRIS_RUNTIME_ARCHIVE'):
        return Path(environ['LUXACRIS_RUNTIME_ARCHIVE'])
    base = environ.get('LOCALAPPDATA')
    return (Path(base) if base else Path.home() / 'AppData' / 'Local') / 'LuxAcris' / 'runtime-archive'


ARCHIVE = archive_root()
BUILT_HERE = 'mpv-patched'      # the player's own mpv build: no release archive, its source instead


def sha256(path):
    with open(path, 'rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def provenance(tools, runtime):
    record = json.loads((tools / runtime / 'luxacris-install.json').read_text(encoding='utf-8'))
    for key in ('release', 'digest') if runtime == BUILT_HERE else ('release', 'url', 'digest'):
        if not isinstance(record.get(key), str) or not record[key]:
            raise SystemExit(f'{tools / runtime / "luxacris-install.json"} has no {key}')
    if '/' in record['release'] or '\\' in record['release'] or record['release'] in ('.', '..'):
        raise SystemExit(f"Unexpected release name {record['release']!r}")
    return record


def built_here_sources(tools, runtime, record=None, patches=ROOT / 'installer' / 'mpv-patches',
                       package=ROOT / 'luxacris'):
    """[(archive-relative path, source file)] of the player's own mpv build: its folder, the corresponding
    source its corresponding-source.txt records (checked), installer/mpv-patches (each patch the build's
    record names checked against its digest there: a tree at another build's patches stops), and the
    package's mpv_build.py that build-mpv.sh runs."""
    recorded = (record or {}).get('patches') or {}     # a build recorded before its patches' digests: unchecked
    for name, digest in recorded.items():
        path = patches / name
        if '/' in name or '\\' in name or not path.is_file() or sha256(path) != digest:
            raise SystemExit(f'{path} is missing or not the patch the build records: this tree is not at its build')
    extra = sorted(path.name for path in patches.glob('*.patch') if path.name not in recorded) if recorded else []
    if extra:
        raise SystemExit(f'{", ".join(extra)} in {patches}: patches the build does not record '
                         '(this tree is not at its build)')
    folder = tools / runtime
    files = [(f'installed/{path.relative_to(folder).as_posix()}', path)
             for path in sorted(folder.rglob('*')) if path.is_file()]
    downloaded = tools / 'mpv-build' / 'sources'
    for line in (folder / 'corresponding-source.txt').read_text(encoding='utf-8').splitlines():
        if not line.strip():
            continue
        digest, name, _url = line.split('  ')
        path = downloaded / name
        if '/' in name or '\\' in name or not path.is_file() or sha256(path) != digest:
            raise SystemExit(f'{path} is missing or not the file corresponding-source.txt records')
        files.append((f'source/{name}', path))
    files += [(f'source/installer/mpv-patches/{path.name}', path) for path in sorted(patches.iterdir()) if path.is_file()]
    files += [(f'source/luxacris/{name}', package / name) for name in ('__init__.py', 'mpv_build.py')]
    return files


def sources(tools, runtime, record):
    """[(archive-relative path, source file)]: the release archive, then the installed folder."""
    if runtime == BUILT_HERE:
        return built_here_sources(tools, runtime, record)
    name = PurePosixPath(urlsplit(record['url']).path).name
    archive = tools / 'downloads' / name
    if not archive.is_file():
        raise SystemExit(f'The release archive {archive} is missing; it cannot be archived from here.')
    digest = 'sha256:' + sha256(archive)
    if digest != record['digest']:
        raise SystemExit(f'{archive} is {digest}, not the recorded {record["digest"]}')
    files = [(f'release/{name}', archive)]
    folder = tools / runtime
    files += [(f'installed/{path.relative_to(folder).as_posix()}', path)
              for path in sorted(folder.rglob('*')) if path.is_file()]
    return files


def archive(runtime, tools=ROOT / '.tools', target_root=ARCHIVE):
    record = provenance(tools, runtime)
    target = target_root / runtime / record['release']
    files = sources(tools, runtime, record)
    entries = {}
    for relative, source in files:
        digest = sha256(source)
        destination = target / relative
        if destination.exists():
            if sha256(destination) != digest:
                raise SystemExit(f'{destination} is already archived with other contents; nothing was changed.')
        else:
            destination.parent.mkdir(parents=True, exist_ok=True)
            partial = destination.with_name(destination.name + '.part')
            shutil.copy2(source, partial)
            if sha256(partial) != digest:
                raise SystemExit(f'The copy of {source} does not match it; {partial} was left for inspection.')
            partial.replace(destination)
        entries[relative] = {'size': source.stat().st_size, 'sha256': digest}
    manifest = {'runtime': runtime, **record, 'files': entries}
    text = json.dumps(manifest, indent=2) + '\n'
    sums = ''.join(f'{entry["sha256"]}  {relative}\n' for relative, entry in entries.items())
    for name, content in (('manifest.json', text), ('SHA256SUMS', sums)):
        path = target / name
        if path.exists():
            old = path.read_text(encoding='utf-8')
            if old != content:
                if name == 'manifest.json' and set(json.loads(old)['files']) - set(entries):
                    raise SystemExit(f'{path} lists files the sources no longer have; nothing was changed.')
                atomic_file.write_text(path, content, newline='\n')
        else:
            path.write_text(content, encoding='utf-8', newline='\n')
    return target, entries


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('runtime', choices=('deno', BUILT_HERE))
    parser.add_argument('--tools', type=Path, default=ROOT / '.tools', help='the .tools folder (default: this checkout\'s)')
    parser.add_argument('--to', type=Path, default=ARCHIVE, help=f'archive root (default {ARCHIVE})')
    args = parser.parse_args(argv)
    target, entries = archive(args.runtime, args.tools.resolve(), args.to)
    size = sum(entry['size'] for entry in entries.values())
    print(f'{target}: {len(entries)} files, {size / 1024**2:.1f} MiB, verified')
    return 0


if __name__ == '__main__':
    sys.exit(main())
