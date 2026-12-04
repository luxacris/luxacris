# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Build Lux Acris for the browser for Firefox from edge-extension/: the same files with a Firefox manifest.

    python scripts/build_firefox_extension.py [--out build/firefox-extension]

writes the folder (Firefox: about:debugging → This Firefox → Load Temporary Add-on…, its manifest.json) and the
package beside it (`<folder>.xpi`, the same files zipped; Firefox installs it for good only once Mozilla has
signed it). The manifest differs from Edge's and Chrome's only where Firefox needs it (firefox_manifest); the
folder also holds the licence texts the extension carries (scripts/extension_licences.py).
"""
import argparse
import io
import json
from pathlib import Path
import re
import shutil
import sys
import zipfile

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from luxacris import atomic_file  # noqa: E402
from luxacris.app_ids import FIREFOX_ADDON_ID  # noqa: E402

if str(ROOT / 'scripts') not in sys.path:
    sys.path.insert(0, str(ROOT / 'scripts'))
import extension_licences  # noqa: E402

SOURCE = ROOT / 'edge-extension'
OUT = ROOT / 'build' / 'firefox-extension'
# MV3 background scripts with storage.session, scripting and the add-on's data declaration
# (data_collection_permissions): Firefox 140, the extended support release.
MIN_VERSION = '140.0'
YOUTUBE = 'Play YouTube videos in the desktop player.'
# Picture processing stays off in Firefox (edge-extension/shared.js, PROCESSING_OFF): its description names
# only what runs there.
FIREFOX_DESCRIPTION = f'{YOUTUBE} For Firefox.'


def background_scripts(source=SOURCE):
    """The scripts background.js imports (its importScripts line), then background.js: Firefox loads them in
    this order as its manifest's background scripts (it has no extension service worker)."""
    text = (source / 'background.js').read_text(encoding='utf-8')
    found = re.findall(r'importScripts\(([^)]*)\)', text)
    if len(found) != 1:
        raise ValueError('background.js must name its scripts in one importScripts(...) call')
    return [*re.findall(r'"([^"]+)"', found[0]), 'background.js']


def firefox_manifest(manifest, source=SOURCE):
    """Edge's and Chrome's manifest made Firefox's: background scripts in place of the service worker; the
    add-on's ID (app_ids.FIREFOX_ADDON_ID, which the native host's registration allows), its oldest Firefox and
    that it collects no data; no `key` (Chrome's ID); no `use_dynamic_url` (a Firefox install's moz-extension
    address is its own already); its own description (FIREFOX_DESCRIPTION)."""
    out = json.loads(json.dumps(manifest))
    out.pop('key', None)
    if 'commands' in out:
        out['commands'].pop('compare-original', None)
        if not out['commands']:
            del out['commands']
    if 'service_worker' not in out.get('background', {}):
        raise ValueError('the manifest has no background service worker')
    out['background'] = {'scripts': background_scripts(source)}
    out['browser_specific_settings'] = {'gecko': {
        'id': FIREFOX_ADDON_ID, 'strict_min_version': MIN_VERSION,
        'data_collection_permissions': {'required': ['none']}}}
    for entry in out.get('web_accessible_resources', []):
        entry.pop('use_dynamic_url', None)
    if not out['description'].startswith(YOUTUBE):
        raise ValueError(f'the description no longer starts with {YOUTUBE!r}')
    out['description'] = FIREFOX_DESCRIPTION
    return out


def an_earlier_build(folder):
    """Whether `folder` is empty or a Firefox build of this extension (its manifest names our add-on)."""
    if not any(folder.iterdir()):
        return True
    try:
        manifest = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
        return manifest['browser_specific_settings']['gecko']['id'] == FIREFOX_ADDON_ID
    except (OSError, ValueError, KeyError, TypeError):
        return False


def remove_build(folder):
    """Delete a build folder, its manifest last: a removal stopped part way (a file held open) leaves a folder the
    next build still knows as its own."""
    for child in folder.iterdir():
        if child.name == 'manifest.json':
            continue
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child)
        else:
            child.unlink()
    (folder / 'manifest.json').unlink(missing_ok=True)
    folder.rmdir()


def an_earlier_package(path):
    """Whether `path` is a package of this extension (its manifest names our add-on)."""
    try:
        with zipfile.ZipFile(path) as z:
            manifest = json.loads(z.read('manifest.json'))
        return manifest['browser_specific_settings']['gecko']['id'] == FIREFOX_ADDON_ID
    except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile):
        return False


def build(out=OUT, source=SOURCE):
    """Write the Firefox folder `out` and `out`.xpi beside it; returns (folder, package). An existing folder or
    package is replaced only when it is an earlier one of this extension (or an empty folder); the source, a
    folder within it or holding it, and a `.xpi` name are refused before anything is written. The folder is made
    as `<out>.building`, its manifest first, and renamed into place: an interrupted build leaves no half folder at
    `out`, and the next build replaces the staging folder (unless the interruption came while its manifest
    was written)."""
    out, source = Path(out).resolve(), Path(source).resolve()
    if out.suffix.lower() == '.xpi':
        raise ValueError(f'{out}: name the folder; the .xpi is written beside it')
    if out == source or out.is_relative_to(source) or source.is_relative_to(out):
        raise ValueError(f'{out}: the source folder, or a folder within it or holding it')
    package = out.with_name(out.name + '.xpi')
    staging = out.with_name(out.name + '.building')
    for folder in (out, staging):
        if folder.exists() and not (folder.is_dir() and an_earlier_build(folder)):
            raise ValueError(f'{folder} exists and is not a Firefox build of this extension: it was left as it is')
    if package.exists() and not (package.is_file() and an_earlier_package(package)):
        raise ValueError(f'{package} exists and is not a package of this extension: it was left as it is')
    manifest = firefox_manifest(json.loads((source / 'manifest.json').read_text(encoding='utf-8')), source)
    clash = extension_licences.clashes(p.relative_to(source).as_posix() for p in source.rglob('*') if p.is_file())
    if clash:
        raise ValueError(f'{source} has files of its own at {clash}, where the licence texts go '
                         '(scripts/extension_licences.py)')
    if staging.exists():
        remove_build(staging)
    staging.mkdir(parents=True)
    (staging / 'manifest.json').write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + '\n',
                                           encoding='utf-8')
    shutil.copytree(source, staging, ignore=shutil.ignore_patterns('manifest.json'), dirs_exist_ok=True)
    for name, path in extension_licences.TEXTS.items():
        (staging / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / path, staging / name)
    files = sorted(p for p in staging.rglob('*') if p.is_file())
    zipped = io.BytesIO()
    with zipfile.ZipFile(zipped, 'w', zipfile.ZIP_DEFLATED) as z:
        for path in files:
            # Fixed times: the same files make the same package.
            info = zipfile.ZipInfo(path.relative_to(staging).as_posix(), date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, path.read_bytes())
    if out.exists():
        remove_build(out)
    staging.rename(out)
    atomic_file.write_bytes(package, zipped.getvalue(), tries=5)    # a package held open: a few tries
    return out, package


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--out', type=Path, default=OUT)
    args = parser.parse_args()
    try:
        folder, package = build(args.out)
    except ValueError as error:
        parser.error(str(error))
    print('Folder:', folder)
    print('Package:', package)


if __name__ == '__main__':
    main()
