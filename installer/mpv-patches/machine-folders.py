# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Which files of a build name a folder of the build machine (build-mpv.sh, "no folder of this machine").

  python machine-folders.py <folders> <build>

<folders>: a UTF-8 text file, one folder per line, as build-mpv.sh writes it. Each is looked for in every file
under <build> in any letter case, with forward slashes, backslashes and doubled backslashes, in UTF-8 and in
UTF-16 LE. Prints each file that holds one, with the folder; exits 1 when a file does, 0 when none does.
"""
import sys
from pathlib import Path


def forms(folders):
    """{bytes to look for (ASCII letters in lower case): the folder it stands for}."""
    found = {}
    for folder in folders:
        folder = folder.strip().replace('\\', '/').rstrip('/')
        if not folder:
            continue
        if len(folder) < 4:
            raise SystemExit(f'machine-folders.py: {folder!r} is too short to look for')
        for text in (folder, folder.replace('/', '\\'), folder.replace('/', '\\\\')):
            for encoding in ('utf-8', 'utf-16-le'):
                found.setdefault(text.encode(encoding).lower(), folder)
    return found


def holders(build, needles):
    """[(file relative to `build`, folder)] for each file of `build` that holds one of `needles`."""
    found = []
    for path in sorted(p for p in Path(build).rglob('*') if p.is_file()):
        data = path.read_bytes().lower()
        for needle, folder in needles.items():
            if needle in data:
                found.append((path.relative_to(build).as_posix(), folder))
                break
    return found


def main(argv):
    if len(argv) != 2:
        raise SystemExit(__doc__)
    folders, build = argv
    needles = forms(Path(folders).read_text(encoding='utf-8').splitlines())
    if not needles:
        raise SystemExit(f'machine-folders.py: no folder in {folders}')
    found = holders(build, needles)
    for name, folder in found:
        print(f'{name}: {folder}')
    return 1 if found else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
