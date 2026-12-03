# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Whether a repackaged build's binaries are the archived full build's (build-mpv.sh, REPACKAGE=<release>).

    python same-binaries.py NEW ARCHIVED

Compares every .exe and .dll in the folder NEW (and its subfolders) with the file at the same place in ARCHIVED (the archived
build's installed/ folder): they must be equal byte for byte but for the two PE header fields that strip
writes anew each time, FILE_HEADER.TimeDateStamp and OPTIONAL_HEADER.CheckSum. Exits 1 on any other
difference, on a binary missing on either side, or on a file that is not a PE image. Only the standard
library: MSYS2's UCRT64 Python runs it.
"""
import struct
import sys
from pathlib import Path


def volatile(data):
    """The byte offsets of FILE_HEADER.TimeDateStamp and OPTIONAL_HEADER.CheckSum, or None if not PE."""
    if len(data) < 0x40 or data[:2] != b'MZ':
        return None
    pe = struct.unpack_from('<I', data, 0x3C)[0]
    optional = pe + 4 + 20                       # after the signature and the 20-byte FILE_HEADER
    if len(data) < optional + 68 or data[pe:pe + 4] != b'PE\0\0':
        return None
    if struct.unpack_from('<H', data, optional)[0] not in (0x10B, 0x20B):    # PE32, PE32+
        return None
    # TimeDateStamp: FILE_HEADER + 4; CheckSum: OPTIONAL_HEADER + 64 (the same offset in PE32 and PE32+)
    return set(range(pe + 8, pe + 12)) | set(range(optional + 64, optional + 68))


def difference(new, old):
    """None when the two images differ at most in the time stamp and checksum, else what differs."""
    a, b = volatile(new), volatile(old)
    if a is None or b is None:
        return 'not a PE image'
    if len(new) != len(old):
        return f'sizes differ ({len(new)} and {len(old)} bytes)'
    if a != b:
        return 'the PE headers are at different places'
    for offset, (x, y) in enumerate(zip(new, old)):
        if x != y and offset not in a:
            return f'differs at byte {offset:#x}'
    return None


def main(argv=None):
    new_dir, old_dir = (Path(arg) for arg in (argv if argv is not None else sys.argv[1:]))
    names = lambda folder: {p.relative_to(folder).as_posix() for p in folder.rglob('*')
                            if p.is_file() and p.suffix.lower() in ('.exe', '.dll')}
    new, old = names(new_dir), names(old_dir)
    problems = [f'{name}: only in {old_dir}' for name in sorted(old - new)]
    problems += [f'{name}: only in {new_dir}' for name in sorted(new - old)]
    for name in sorted(new & old):
        found = difference((new_dir / name).read_bytes(), (old_dir / name).read_bytes())
        if found:
            problems.append(f'{name}: {found}')
    for problem in problems:
        print(problem, file=sys.stderr)
    print(f'{len(new & old)} binaries compared with {old_dir}: '
          + ('the same but their time stamps and checksums' if not problems else f'{len(problems)} differ'))
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
