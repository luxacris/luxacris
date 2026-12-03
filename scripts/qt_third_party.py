# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Qt's attributions for the third-party code inside the Qt and shiboken6 DLLs and plugins the build ships:
installer/licenses/Qt-third-party.txt, each part's name, version, use, licence, copyright and licence text,
from the qt_attribution.json files of the Qt sources the source offer names (installer/offer-sources.json),
each archive checked against its SHA-256 there. Only the archives' members are read; nothing is extracted.

After a Qt update, with the offer's store holding the new archives (build_release.offer_store, or a folder):

    python scripts/qt_third_party.py [folder]

then set installer/licenses/SOURCES.json's "made" entry to the SHA-256 it prints (docs/dev/third-party.md,
How the build carries the texts). --check compares instead: it writes nothing and fails when the kept text
differs. Every entry of the archives must be in SHIPPED, SAME_AS (shipped under a SHIPPED entry's licence and
copyright, checked) or LEFT_OUT: a part a new Qt adds stops the script until it is sorted into one of them."""
import argparse
import collections
import hashlib
import json
import posixpath
import re
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OFFER_SOURCES = ROOT / 'installer/offer-sources.json'
OUT = ROOT / 'installer/licenses/Qt-third-party.txt'
# The parts inside what the build ships (Qt6Core, Qt6Gui, Qt6Network, Qt6Widgets, Qt6Svg, the plugins
# offer-sources.json lists, shiboken6), by their qt_attribution.json Id; an Id that several entries of one archive
# share is named as Id@folder (the folder of its qt_attribution.json).
SHIPPED = {
    'qtbase': [
        # Qt Core
        'blake2', 'doubleconversion', 'easing', 'md4', 'md5', 'pcre2', 'pcre2-sljit', 'rfc6234', 'sha1',
        'sha3_endian', 'sha3_keccak', 'siphash', 'tinycbor', 'zlib', 'tlexpected', 'tika-mimetypes',
        'unicode-character-database', 'unicode-cldr',
        # Qt GUI, its image plugins and the Windows platform plugin
        'd3d12memoryallocator', 'vulkanmemoryallocator', 'emoji-segmenter', 'freetype', 'freetype-zlib',
        'freetype-bdf', 'freetype-pcf', 'harfbuzz-ng', 'icc-srgb-color-profile', 'libjpeg', 'libpng', 'md4c',
        'wintab', 'opengl-headers', 'opengl-es2-headers', 'grayraster', 'smooth-scaling-algorithm',
        'xserverhelper', 'rhi-miniengine-d3d12-mipmap', 'aglfn', 'vulkan-xml-spec', 'webgradients',
        # Qt Network
        'psl-data', 'libpsl',
    ],
    'qtimageformats': ['libtiff', 'libwebp'],
    'qtsvg': ['xsvg'],
    # shiboken6's signature support (Shiboken.pyd, shiboken6.abi3.dll)
    'pyside-setup': ['python@sources/shiboken6/shibokenmodule/files.dir/shibokensupport/signature'],
}
# The entries not shipped: the build system's, the tests', other platforms', modules not frozen and examples.
LEFT_OUT = {
    'qtbase': [
        # the build system and tests
        'extra-cmake-modules', 'kwin', 'cmake-runcmake-test-modules', 'catch2', 'cycle', 'linuxperf', 'valgrind',
        'android-gradle-wrapper',
        # other platforms
        'android-native-style', 'appmenu', 'cocoa-platform-plugin', 'dejayvu', 'forkfd', 'pixman',
        'qeventdispatcher_cf', 'xcb-xinput', 'fractional-scale-v1', 'presentation-time.xml',
        'wayland-color-management-protocol', 'wayland-eglstream-controller', 'wayland-fullscreen-protocol',
        'wayland-linux-dmabuf-unstable-v1', 'wayland-pointer-gestures-protocol', 'wayland-pointer-warp-protocol',
        'wayland-primary-selection-protocol', 'wayland-protocol', 'wayland-scaler-protocol',
        'wayland-session-management-protocol', 'wayland-tablet-protocol', 'wayland-text-input-unstable-v1',
        'wayland-text-input-unstable-v2', 'wayland-text-input-unstable-v3', 'wayland-viewporter-protocol',
        'wayland-xdg-activation', 'wayland-xdg-decoration-protocol', 'wayland-xdg-output-protocol',
        'wayland-xdg-shell-protocol', 'wayland-xdg-system-bell-protocol', 'wayland-xdg-toplevel-icon-protocol',
        'wlr-data-control-unstable-v1-protocol', 'xdg-dialog-v1', 'xdg-foreign-unstable-v2',
        # modules not frozen: Qt SQL's SQLite, Qt D-Bus
        'sqlite', 'libdbus-1-headers',
    ],
    'qtimageformats': [],
    'qtsvg': [],
    'pyside-setup': [
        # examples
        'colorpaletteclient', 'markdowneditor-marked', 'markdowneditor-markdowncss', 'simplebrowser-tango',
    ],
}
# Entries shipped under the same licence and copyright as a SHIPPED one, named in its section ("Also in"): {module:
# {key: the SHIPPED key}}. The script checks the copyright lines are equal and the SHIPPED entry's licence text
# stands, word for word, in the other's licence file. libshiboken's Python 3.7.0 buffer code (in
# shiboken6.abi3.dll) names a C header, bufferprocs_py37.h, as its licence file; its comment holds the PSF
# agreement the signature code's PSF-3.7.0.txt holds.
SAME_AS = {
    'pyside-setup': {
        'python@sources/shiboken6/libshiboken': 'python@sources/shiboken6/shibokenmodule/files.dir/shibokensupport/signature',
    },
}
RULE = '=' * 100


def archives(folder, shipped=None):
    """{module: archive path} of the shipped parts' modules (SHIPPED), each checked against offer-sources.json."""
    files = json.loads(OFFER_SOURCES.read_text(encoding='utf-8'))['files']
    found = {}
    for module in SHIPPED if shipped is None else shipped:
        name = next(n for n in files if n.startswith(f'{module}-everywhere-src-'))
        path = Path(folder) / name
        if not path.is_file():
            raise SystemExit(f'{path} is missing (installer/offer-sources.json names it).')
        if hashlib.sha256(path.read_bytes()).hexdigest() != files[name]['sha256']:
            raise SystemExit(f'{path} is not the archive installer/offer-sources.json pins.')
        found[module] = path
    return found


def members(path):
    """{member name without the archive's top folder: bytes} of the archive's files (read, never extracted)."""
    with tarfile.open(path) as tar:
        return {m.name.split('/', 1)[1]: tar.extractfile(m).read() for m in tar
                if m.isfile() and '/' in m.name}


def entries(files):
    """[(json member, entry)] of every qt_attribution.json in the archive."""
    found = []
    for name in sorted(n for n in files if n.endswith('qt_attribution.json')):
        data = json.loads(files[name].decode('utf-8'), strict=False)
        found += [(name, entry) for entry in (data if isinstance(data, list) else [data])]
    return found


def chosen(module, files, shipped, left_out, same_as=None):
    """[(json member, entry, [(json member, entry) shipped under its terms])] of the module's shipped parts in
    SHIPPED's order. Stops for a part not found, an entry neither shipped nor left out (nor SAME_AS), one named
    twice, or two entries of one key (an Id repeated in one file)."""
    same_as = same_as or {}
    found = entries(files)
    count = collections.Counter(entry['Id'] for _, entry in found)
    keyed = {entry['Id'] if count[entry['Id']] == 1 else f"{entry['Id']}@{posixpath.dirname(where)}": (where, entry)
             for where, entry in found}
    if len(keyed) != len(found):
        raise SystemExit(f'{module}: an Id repeated in one qt_attribution.json')
    missing = [key for key in [*shipped, *same_as, *same_as.values()] if key not in keyed]
    if missing:
        raise SystemExit(f'{module}: no qt_attribution.json entry {missing}')
    named = [*shipped, *left_out, *same_as]
    twice = sorted(key for key, n in collections.Counter(named).items() if n > 1)
    if twice:
        raise SystemExit(f'{module}: {twice} named twice (SHIPPED, LEFT_OUT, SAME_AS)')
    unsorted = sorted(set(keyed) - set(named))
    if unsorted:
        raise SystemExit(f'{module}: {unsorted} neither shipped nor left out (SHIPPED, SAME_AS, LEFT_OUT)')
    strays = sorted(key for key, kept in same_as.items() if kept not in shipped)
    if strays:
        raise SystemExit(f'{module}: {strays} under the terms of an entry not shipped')
    return [(*keyed[key], [keyed[other] for other, kept in same_as.items() if kept == key]) for key in shipped]


def words(text):
    return ' '.join(text.split())


def same_terms(files, kept, other):
    """Stops unless the entry `other` has `kept`'s copyright lines and each of its licence texts, word for word,
    in its own licence files. Contained, not equal: such a licence file can be a source file whose comment holds
    the text (bufferprocs_py37.h)."""
    (where, entry), (other_where, other_entry) = kept, other
    theirs = ' '.join(words(body) for _, body in texts(files, other_where, other_entry))
    if (copyright_lines(files, where, entry) != copyright_lines(files, other_where, other_entry)
            or not all(words(body) in theirs for _, body in texts(files, where, entry))):
        raise SystemExit(f"{other_where}: {other_entry['Id']}'s licence or copyright is not {where}'s")


def member(where, name):
    """The archive member `name` names, relative to the folder of the qt_attribution.json `where`."""
    return posixpath.normpath(posixpath.join(posixpath.dirname(where), name))


def place(where, entry):
    """Where the entry's code is: its Path, or else the folder of its qt_attribution.json."""
    return member(where, entry['Path']) if entry.get('Path') else posixpath.dirname(where)


def read(files, path, part):
    if path not in files:
        raise SystemExit(f'{part}: {[path]} not in the archive')
    return files[path].decode('utf-8').replace('\r\n', '\n').rstrip()


def texts(files, where, entry):
    """[(file name, text)] of the entry's licence: its own files, or else Qt's copy of each licence it names
    (LICENSES/<id>.txt)."""
    own = entry.get('LicenseFiles') or ([entry['LicenseFile']] if entry.get('LicenseFile') else [])
    if own:
        paths = [member(where, name) for name in own]
    else:
        ids = [i for i in re.split(r'\s+(?:OR|AND|WITH)\s+|[()]', entry['LicenseId']) if i.strip()]
        paths = [f'LICENSES/{i.strip()}.txt' for i in ids]
    missing = [p for p in paths if p not in files]
    if missing:
        raise SystemExit(f"{entry['Id']}: {missing} not in the archive")
    return [(posixpath.basename(p), read(files, p, entry['Id'])) for p in paths]


def lines(value):
    return value if isinstance(value, list) else str(value or '').splitlines()


def copyright_lines(files, where, entry):
    """The entry's Copyright lines, then those of its CopyrightFile."""
    found = [line.strip() for line in lines(entry.get('Copyright'))]
    if entry.get('CopyrightFile'):
        found += read(files, member(where, entry['CopyrightFile']), entry['Id']).splitlines()
    return [line for line in found if line.strip()]


def text(found, version, shipped=None, left_out=None, same_as=None):
    """The attributions: a heading, then each shipped part (SHIPPED) in its module's order; found: {module: its
    archive's members}."""
    shipped = SHIPPED if shipped is None else shipped
    left_out = LEFT_OUT if left_out is None else left_out
    same_as = SAME_AS if same_as is None else same_as
    out = [f'Qt {version}: the third-party code inside the Qt and shiboken6 DLLs and plugins Lux Acris ships', '',
           "Qt's own record of each part (the qt_attribution.json files of its sources: "
           + ', '.join(f'{module}-everywhere-src-{version}' for module in shipped) + '), with its licence text.',
           'The Qt DLLs and plugins themselves are under the GNU LGPL version 3 (Qt-LGPL-3.0-only.txt).', '']
    for module, keys in shipped.items():
        files = found[module]
        for where, entry, others in chosen(module, files, keys, left_out.get(module, []), same_as.get(module)):
            licence = ' '.join(filter(None, [entry.get('License'),
                                             f"({entry['LicenseId']})" if entry.get('LicenseId') else None]))
            out += [RULE, f"{entry['Name']}" + (f" {entry['Version']}" if entry.get('Version') else ''),
                    f"In: Qt {module}, {place(where, entry)} (Id {entry['Id']})"]
            for other_where, other in others:
                same_terms(files, (where, entry), (other_where, other))
                out += [f"Also in: Qt {module}, {place(other_where, other)} (Id {other['Id']}), with the same "
                        'licence and copyright']
            out += [f'Used: {line}' for line in lines(entry.get('QtUsage'))]
            out += [f'Licence: {licence}']
            out += [f'Copyright: {line}' for line in copyright_lines(files, where, entry)]
            for name, body in texts(files, where, entry):
                out += ['', f'Licence file: {name}', '', body]
    return '\n'.join(out).rstrip() + '\n'


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('folder', nargs='?', help="the folder holding the source offer's Qt archives (default: "
                        'the offer\'s store, LUXACRIS_SOURCE_OFFER)')
    parser.add_argument('--out', type=Path, default=OUT)
    parser.add_argument('--check', action='store_true', help='compare with the kept text; write nothing')
    args = parser.parse_args()
    if args.folder is None:
        import build_release
        args.folder = build_release.offer_store()
    version = json.loads(OFFER_SOURCES.read_text(encoding='utf-8'))['versions']['Qt']
    found = {module: members(path) for module, path in archives(args.folder).items()}
    data = text(found, version).encode('utf-8')
    if args.check:
        same = args.out.is_file() and args.out.read_bytes() == data
        print(f"{args.out}: {'the same as' if same else 'differs from'} what the archives make")
        return 0 if same else 1
    args.out.write_bytes(data)
    print(f'{args.out}: {len(data)} bytes, SHA-256 {hashlib.sha256(data).hexdigest()}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
