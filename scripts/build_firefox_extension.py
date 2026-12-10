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
import fnmatch
from html.parser import HTMLParser
import io
import json
from pathlib import Path
import posixpath
from urllib.parse import urlsplit
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from luxacris import atomic_file  # noqa: E402
from luxacris.app_ids import FIREFOX_ADDON_ID, RELEASES  # noqa: E402

if str(ROOT / 'scripts') not in sys.path:
    sys.path.insert(0, str(ROOT / 'scripts'))
import extension_package  # noqa: E402
import extension_licences  # noqa: E402

SOURCE = ROOT / 'edge-extension'
OUT = ROOT / 'build' / 'firefox-extension'
# MV3 background scripts with storage.session, scripting and the add-on's data declaration
# (data_collection_permissions): Firefox 140, the extended support release.
MIN_VERSION = '140.0'
UPDATES = 'firefox-updates.json'
UPDATE_URL = f'{RELEASES}/latest/download/{UPDATES}'
REQUIRED_DATA = ['browsingActivity', 'websiteActivity']
YOUTUBE = 'Play YouTube videos in the desktop player.'
# Picture processing stays off in Firefox (edge-extension/shared.js, PROCESSING_OFF): its description names
# only what runs there.
FIREFOX_DESCRIPTION = f'{YOUTUBE} For Firefox.'


def background_scripts(source=SOURCE):
    """The scripts background.js imports (its importScripts line), then background.js: Firefox loads them in
    this order as its manifest's background scripts (it has no extension service worker)."""
    text = (source / 'background.js').read_text(encoding='utf-8')
    found = re.findall(r'(?<!\.)\bimportScripts\(([^)]*)\)', text)
    if len(found) != 1:
        raise ValueError('background.js must name its scripts in one importScripts(...) call')
    return [*re.findall(r'"([^"]+)"', found[0]), 'background.js']


def firefox_manifest(manifest, source=SOURCE):
    """Edge's and Chrome's manifest made Firefox's: background scripts in place of the service worker; the
    add-on's ID (app_ids.FIREFOX_ADDON_ID, which the native host's registration allows), its oldest Firefox and
    its native-player data permissions; no `key` (Chrome's ID); no `use_dynamic_url` (a Firefox install's moz-extension
    address is its own already); its own description (FIREFOX_DESCRIPTION)."""
    out = json.loads(json.dumps(manifest))
    out.pop('key', None)
    if 'service_worker' not in out.get('background', {}):
        raise ValueError('the manifest has no background service worker')
    package = extension_package.inventory((source / 'shared.js').read_text(encoding='utf-8'))
    firefox = package['browsers']['firefox']
    if not firefox['processing']:
        picture = package['processing']
        out['permissions'] = [p for p in out['permissions'] if p not in picture['permissions']]
        optional = [p for p in out.pop('optional_host_permissions', []) if p not in picture['optional_hosts']]
        if optional:
            out['optional_host_permissions'] = optional
        out.pop('sandbox', None)       # the read page of picture processing (processing/sandbox.html)
    out['background'] = {'scripts': background_scripts(source)}
    out['browser_specific_settings'] = {'gecko': {
        'id': FIREFOX_ADDON_ID, 'strict_min_version': MIN_VERSION,
        'update_url': UPDATE_URL,
        'data_collection_permissions': {'required': REQUIRED_DATA,
                                        'optional': firefox['signInData']}}}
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


def build(out=OUT, source=SOURCE, *, root=ROOT):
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
                                           encoding='utf-8', newline='\n')
    paths = {p.relative_to(source).as_posix(): p for p in source.rglob('*') if p.is_file()}
    selected = extension_package.files_for('firefox', paths)
    for name, path in selected.items():
        if name == 'manifest.json':
            continue
        target = staging / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
    for name, path in extension_licences.TEXTS.items():
        (staging / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / path, staging / name)
    files = sorted(p for p in staging.rglob('*') if p.is_file())
    zipped = io.BytesIO()
    with zipfile.ZipFile(zipped, 'w', zipfile.ZIP_DEFLATED) as z:
        for path in files:
            # Fixed times: the same files make the same package.
            info = zipfile.ZipInfo(path.relative_to(staging).as_posix(), date_time=(2026, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, path.read_bytes())
    validate_submission(manifest, zipped)
    if out.exists():
        remove_build(out)
    staging.rename(out)
    atomic_file.write_bytes(package, zipped.getvalue(), tries=5)    # a package held open: a few tries
    return out, package


def submission(root, commit, version, dest):
    """Make the unsigned XPI and its reproducible sources from the release commit."""
    import build_installer as bi

    dest.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as work:
        inputs = Path(work) / 'source'
        extension = inputs / 'edge-extension'
        for name, (_, data) in bi.extension_files(root, commit, 'firefox').items():
            path = extension / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        inputs_needed = {'scripts/build_firefox_extension.py', 'scripts/extension_licences.py', 'scripts/extension_package.py',
                         'luxacris/__init__.py', 'luxacris/app_ids.py', 'luxacris/atomic_file.py',
                         *extension_licences.TEXTS.values()}
        for name, (_, data) in bi.commit_files(root, commit, paths=inputs_needed).items():
            path = inputs / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        # Use the same entry point and inputs as the source package's reproduction command.
        folder, xpi = build(Path(work) / 'firefox-extension', extension, root=inputs)
        manifest = json.loads((folder / 'manifest.json').read_bytes())
        if manifest['version'] != version:
            raise ValueError('The Firefox manifest version differs from the release version.')
        linter = shutil.which('web-ext') or shutil.which('web-ext', path=str(root / 'node_modules/.bin'))
        if linter:
            subprocess.run([linter, 'lint', '--self-hosted', '--source-dir', str(folder)], check=True)
        else:
            print('web-ext lint unavailable. Built-in package checks passed.')
        target = dest / 'firefox-extension.xpi'
        atomic_file.write_bytes(target, xpi.read_bytes())
        (inputs / 'README.txt').write_text(
            f'Tested on Windows with Python {sys.version.split()[0]}. Only the standard library is needed.\n'
            'Extract this archive. From its root on Linux run python3 scripts/build_firefox_extension.py\n'
            'On Windows run python scripts/build_firefox_extension.py\n'
            'The unsigned package is build/firefox-extension.xpi.\n', encoding='utf-8', newline='\n')
        archive = dest / 'firefox-extension-source.zip'
        with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as z:
            for path in sorted(inputs.rglob('*')):
                if path.is_file():
                    z.write(path, path.relative_to(inputs))
        return target, archive


def css_files(text):
    return re.findall(r"""(?:url\(\s*|@import\s+)['"]?([^'"\s)]+)""", text)


class PageFiles(HTMLParser):
    def __init__(self):
        super().__init__()
        self.references = []
        self.in_style = False

    def handle_starttag(self, tag, attrs):
        self.in_style = tag == 'style'
        self.references.extend(value for key, value in attrs if key in ('src', 'href', 'poster') and value)
        for key, value in attrs:
            if key == 'style' and value:
                self.references.extend(css_files(value))

    def handle_endtag(self, tag):
        if tag == 'style':
            self.in_style = False

    def handle_data(self, data):
        if self.in_style:
            self.references.extend(css_files(data))


def _archive_shared(xpi):
    with zipfile.ZipFile(xpi) as z:
        return z.read('shared.js').decode('utf-8')


def validate_submission(manifest, xpi):
    """The MV3 package fields and file references used by this extension."""
    if manifest.get('manifest_version') != 3 or not isinstance(manifest.get('name'), str) or not manifest['name']:
        raise ValueError('Firefox needs a Manifest V3 extension with a name')
    if not re.fullmatch(r'(?:0|[1-9][0-9]{0,8})(?:\.(?:0|[1-9][0-9]{0,8})){0,3}', manifest.get('version', '')):
        raise ValueError('Firefox needs a version with one to four numeric parts of at most nine digits')
    gecko = manifest['browser_specific_settings']['gecko']
    addon_id = gecko['id']
    if (addon_id != FIREFOX_ADDON_ID or len(addon_id) > 80
            or not re.fullmatch(r'[A-Za-z0-9._-]*@[A-Za-z0-9._-]+', addon_id)):
        raise ValueError('The Firefox add-on ID must match the native host and be a valid extension ID')
    grant = extension_package.inventory(_archive_shared(xpi))['browsers']['firefox']['signInData']
    if gecko.get('data_collection_permissions') != {'required': REQUIRED_DATA, 'optional': grant} or gecko.get('update_url') != UPDATE_URL:
        raise ValueError('The Firefox data declaration and update address are required for this package')
    action = manifest['action']
    references = [*manifest['icons'].values(), *action['default_icon'].values(), action['default_popup'],
                  *manifest['background']['scripts']]
    for script in manifest['content_scripts']:
        references.extend([*script.get('js', []), *script.get('css', [])])
    for entry in manifest['web_accessible_resources']:
        references.extend(entry['resources'])
    with zipfile.ZipFile(xpi) as z:
        names = set(z.namelist())
        if json.loads(z.read('manifest.json')) != manifest or z.testzip():
            raise ValueError('The Firefox archive is damaged')
        reached = {'manifest.json', *extension_licences.TEXTS, 'icons/LICENSE.txt', 'icons/README.md'}
        pending = list(references)
        while pending:
            pattern = pending.pop()
            matches = [name for name in names if fnmatch.fnmatchcase(name, pattern)]
            if not matches:
                raise ValueError(f'The Firefox package references a missing file: {pattern}')
            for name in set(matches) - reached:
                reached.add(name)
                local = []
                if name.endswith('.html'):
                    page = PageFiles()
                    page.feed(z.read(name).decode('utf-8'))
                    local = page.references
                elif name.endswith('.css'):
                    local = css_files(z.read(name).decode('utf-8'))
                elif name.endswith('.js'):
                    script = z.read(name).decode('utf-8')
                    # Module imports are relative to the script. runtime.getURL is relative to the extension root.
                    local = re.findall(r'''\b(?:from\s+|import\s*\(?\s*)["'](\.[^"']+)["']''', script)
                    local += ['/' + p for p in re.findall(r'''\bruntime\.getURL\(\s*["']([^"']+)["']\s*\)''', script)]
                for ref in local:
                    url = urlsplit(ref)
                    if url.path and not url.scheme and not url.netloc:
                        pending.append(posixpath.normpath(posixpath.join(posixpath.dirname(name), url.path)).lstrip('/'))
        if extra := sorted(names - reached):
            raise ValueError(f'The Firefox package carries unreferenced files: {extra}')
    if (xpi.getbuffer().nbytes if isinstance(xpi, io.BytesIO) else xpi.stat().st_size) > 200_000_000:
        raise ValueError('The Firefox package exceeds the 200 MB submission limit')


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--out', type=Path)
    parser.add_argument('--submission', action='store_true',
                        help='build the unsigned add-on and sources at the release commit. In-page picture processing is off in Firefox')
    args = parser.parse_args()
    try:
        if args.submission:
            import build_release
            commit, version, _, _ = build_release.release_input(ROOT)
            package, sources = submission(ROOT, commit, version, args.out or ROOT / 'build/firefox-submission')
            print(f'Unsigned submission for {version} at {commit[:12]}:', package)
            print('Source package:', sources)
            print('Before upload, see Firefox signing in docs/dev/release.md, including the optional sign-in consent.')
            return
        folder, package = build(args.out or OUT)
    except ValueError as error:
        parser.error(str(error))
    print('Folder:', folder)
    print('Package:', package)


if __name__ == '__main__':
    main()
