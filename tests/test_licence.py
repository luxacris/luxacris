# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Licensing (README, "Licence"): every tracked file states its licence, in its own SPDX lines or in
REUSE.toml; Restore, Double, Sharpen and Dither, with their weights and the helpers they share, are
Apache-2.0 (NOTICE) and import no GPL module (their browser scripts import nothing); the six GPL-3.0-only
plugins carry that licence alone; the official licence texts are unmodified; every generated shader carries its
plugin's licence line, but the form after a Dolby Vision enhancement layer, GPL-3.0-only."""
import ast
import hashlib
from pathlib import Path
import re
import importlib.util
import shutil
import subprocess
import sys
import tomllib

import pytest


from luxacris import chroma, denoise, dither, doubler, downscale, motion, rca, sharpen, upscale
from luxacris.hook_gate import SHADER_LICENCE
from luxacris.pmp_deband import shader as pmp
from luxacris.shader_write import APACHE, COPYRIGHT, GPL, GPL_ONLY, SPDX_TAG, licence_line

ROOT = Path(__file__).resolve().parents[1]
# The official texts, byte for byte. The GPL: gnu.org's gpl-3.0.txt in its earlier official revision
# (http:// URLs; the current one differs only in them). Apache: apache.org's LICENSE-2.0.txt. CC BY
# 4.0: https://creativecommons.org/licenses/by/4.0/legalcode.txt, fetched 2026-10-19.
GPL3_SHA256 = '8ceb4b9ee5adedde47b31e975c1d90c73ad27b6b165a1dcd80c7c545eb65b903'
APACHE2_SHA256 = 'cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30'
CC_BY4_SHA256 = '9ba9550ad48438d0836ddab3da480b3b69ffa0aac7b7878b5a0039e7ab429411'
# LGPL 2.1 (the patch to mpv): gnu.org's lgpl-2.1.txt.
LGPL21_SHA256 = '20e50fe7aae3e56378ebf0417d9de904f55a0e61e4df315333e632a4d3555d95'
# GPL 2 (the patch's hunk of mpv's manual): mpv's LICENSE.GPL at e470f8986e, installer/licenses/mpv-GPLv2.txt.
GPL2_SHA256 = 'edaef632cbb643e4e7a221717a6c441a4c1a7c918e6e4d56debc3d8739b233f6'
# BSD-3-Clause and MIT (ReShade's add-on headers, in games/reshade/addon.cs): the SPDX License List's
# texts, fetched 2026-10-21.
BSD3_SHA256 = '5a93d5831e1297ab10fe643e1a631e83be392896da14ee2951285a79012df69d'
MIT_SHA256 = 'b05785f9f18e6716bab63424b11454513b9943a222595b70411009202fc592b5'
OFFICIAL = {'LICENSE': GPL3_SHA256, 'LICENSES/GPL-3.0-or-later.txt': GPL3_SHA256,
            'LICENSES/GPL-3.0-only.txt': GPL3_SHA256,
            'LICENSES/Apache-2.0.txt': APACHE2_SHA256, 'LICENSES/CC-BY-4.0.txt': CC_BY4_SHA256,
            'LICENSES/LGPL-2.1-or-later.txt': LGPL21_SHA256, 'LICENSES/GPL-2.0-or-later.txt': GPL2_SHA256,
            'LICENSES/BSD-3-Clause.txt': BSD3_SHA256, 'LICENSES/MIT.txt': MIT_SHA256}
# Apache-2.0, as NOTICE lists them: Restore, Double, Sharpen and Dither, their weights, the helpers
# they share, the browser's Restore, Double and Sharpen, and the package root (a docstring) they import through.
# Everything else of ours is GPL-3.0-or-later, but the GPL-3.0-only plugins below, the
# documentation (CC BY 4.0), the logo and wordmark (their own terms) and the patch to mpv
# (LGPL-2.1-or-later AND GPL-2.0-or-later), which REUSE.toml annotates.
APACHE_PATHS = ('luxacris/__init__.py', 'luxacris/rca/', 'luxacris/doubler/', 'tests/doubler_nets/', 'luxacris/sharpen.py',
                'luxacris/dither.py', 'luxacris/shaders/', 'luxacris/hook_gate.py', 'luxacris/pixel_formats.py',
                'luxacris/shader_write.py', 'luxacris/atomic_file.py', 'luxacris/gpu_context.py',
                'luxacris/web_glsl.py',
                'luxacris/web_restore.py', 'luxacris/web_double.py', 'luxacris/web_sharpen.py',
                'edge-extension/processing/restore.js', 'edge-extension/processing/double.js',
                'edge-extension/processing/sharpen.js')
# The six GPL-3.0-only plugins (Deband, Downscale, Motion, Upscale, Denoise, Chroma), with Deband's browser
# and games versions, and the forms of a plugin's shader file for another hook stage: plain GPL-3.0-only, with no
# other licence and no other wording; only the games version's addon.cs adds the licence of the ReShade add-on
# headers it holds parts of (RESHADE_API).
GPL_ONLY_PATHS = ('luxacris/pmp_deband/', 'luxacris/downscale.py', 'luxacris/motion.py', 'luxacris/upscale.py',
                'luxacris/denoise.py', 'luxacris/chroma.py', 'luxacris/web_deband.py', 'luxacris/game_deband.py',
                'luxacris/web_denoise.py', 'edge-extension/processing/denoise.js',
                'luxacris/web_rescale.py', 'edge-extension/processing/upscale.js', 'edge-extension/processing/downscale.js',
                'edge-extension/processing/deband.js', 'tests/data/browser/deband-reference.js',
                'games/reshade/addon.cs', 'games/reshade/entry.il',
                'scripts/build_reshade_addon.py', 'scripts/reshade_harness/', 'games/reshade/INSTALL.txt',
                'luxacris/shader_forms.py')
RESHADE_API = {'games/reshade/addon.cs': f'{GPL_ONLY} AND (BSD-3-Clause OR MIT)'}
# Files with a comment syntax carry their own SPDX lines; the rest are annotated in REUSE.toml.
COMMENTED = {'.py', '.sh', '.ps1', '.cmd', '.lua', '.js', '.cjs', '.cs', '.il', '.iss', '.toml', '.gitignore',
             '.gitattributes'}
# What REUSE itself skips: licence texts by their names, and the LICENSES folder.
LICENCE_FILE = re.compile(r'(LICEN[CS]E|COPYING)([-.].*)?')
HEADER_LINES = 4        # the SPDX lines are in a file's first lines (after a shebang or `@echo off`)


def tracked():
    if not shutil.which('git') or not (ROOT / '.git').exists():
        pytest.skip('needs the git checkout')
    out = subprocess.run(['git', 'ls-files', '-z'], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return [rel for rel in out.split('\0') if rel and (ROOT / rel).is_file()]


def reuse_skips(rel):
    return rel.startswith('LICENSES/') or rel == 'REUSE.toml' or bool(LICENCE_FILE.fullmatch(Path(rel).name))


def glob_regex(pattern):
    """REUSE.toml's globs: `*` within a folder, `**` (and `**/`) across folders."""
    out, i = [], 0
    while i < len(pattern):
        if pattern.startswith('**/', i):
            out.append('.*')
            i += 3
        elif pattern.startswith('**', i):
            out.append('.*')
            i += 2
        elif pattern[i] == '*':
            out.append('[^/]*')
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile(''.join(out))


def annotations():
    with open(ROOT / 'REUSE.toml', 'rb') as file:
        data = tomllib.load(file)
    assert data['version'] == 1
    notes = []
    for note in data['annotations']:
        paths = [note['path']] if isinstance(note['path'], str) else note['path']
        assert note['SPDX-FileCopyrightText'], paths
        notes.append(([glob_regex(p) for p in paths], note['SPDX-License-Identifier'],
                      note.get('precedence', 'closest')))
    return notes


def annotated(rel, notes):
    """(licence, precedence) REUSE.toml gives a file (the last matching annotation wins), or None."""
    found = None
    for regexes, expr, precedence in notes:
        if any(r.fullmatch(rel) for r in regexes):
            found = expr, precedence
    return found


def own_header(rel):
    """(licence, has the copyright line) from a file's first lines, or (None, False)."""
    head = (ROOT / rel).read_bytes()[:4000].decode('utf-8', errors='replace').splitlines()[:HEADER_LINES]
    found = [re.search(re.escape(SPDX_TAG) + r' (.+?)\s*$', line) for line in head]
    expr = next((m[1] for m in found if m), None)
    return expr, any(line.endswith(COPYRIGHT) for line in head)


def ours(rel):
    """The licence of one of our source files by APACHE_PATHS and GPL_ONLY_PATHS."""
    if rel in RESHADE_API:
        return RESHADE_API[rel]
    return APACHE if rel.startswith(APACHE_PATHS) else GPL_ONLY if rel.startswith(GPL_ONLY_PATHS) else GPL


def test_official_licence_texts_are_unmodified():
    # Byte-exact, so .gitattributes keeps git from converting their line endings.
    for rel, digest in OFFICIAL.items():
        assert hashlib.sha256((ROOT / rel).read_bytes()).hexdigest() == digest, rel
    attributes = (ROOT / '.gitattributes').read_text(encoding='utf-8').splitlines()
    assert 'LICENSE text eol=lf' in attributes and 'LICENSES/** text eol=lf' in attributes


def test_every_tracked_file_states_its_licence():
    notes = annotations()
    wrong = []
    for rel in tracked():
        if reuse_skips(rel):
            continue
        name = Path(rel).name
        suffix = Path(rel).suffix or (name if name.startswith('.') else '')
        expr, copyright = own_header(rel)
        note = annotated(rel, notes)
        if suffix in COMMENTED:
            if (expr, copyright) != (ours(rel), True):
                wrong.append(f'{rel}: header {expr!r} (copyright line: {copyright}), want {ours(rel)!r}')
            if note and note[1] == 'override':
                wrong.append(f'{rel}: REUSE.toml overrides its own header')
        elif note is None:
            wrong.append(f'{rel}: no SPDX lines and no REUSE.toml annotation')
        elif rel.startswith(APACHE_PATHS) and note[0] != APACHE:
            wrong.append(f'{rel}: REUSE.toml says {note[0]!r}, NOTICE lists it as Apache-2.0')
        elif rel.startswith(GPL_ONLY_PATHS) and note[0] != GPL_ONLY:
            wrong.append(f'{rel}: REUSE.toml says {note[0]!r}, want {GPL_ONLY!r}')
        elif expr is not None and note[1] != 'override':
            wrong.append(f'{rel}: SPDX lines in a file REUSE.toml annotates')
    assert not wrong, '\n'.join(wrong)


def test_every_licence_used_has_its_text_and_every_text_is_used():
    used = {expr for _, expr, _ in annotations()} | {APACHE, GPL, GPL_ONLY}
    used |= {own_header(rel)[0] for rel in tracked() if not reuse_skips(rel)} - {None}
    ids = {i.strip('()') for expr in used for i in re.split(r'\s+(?:AND|OR|WITH)\s+', expr)}
    assert ids == {p.stem for p in (ROOT / 'LICENSES').iterdir()}
    assert ids == {'GPL-3.0-or-later', 'GPL-3.0-only', 'Apache-2.0', 'CC-BY-4.0', 'LGPL-2.1-or-later',
                   'GPL-2.0-or-later', 'BSD-3-Clause', 'MIT',
                   'LicenseRef-LuxAcris-Logo',
                   'LicenseRef-Third-Party-Texts'}


def test_nothing_else_is_annotated_apache():
    # The reverse of NOTICE: REUSE.toml gives Apache-2.0 only to the Apache paths, NOTICE itself and the
    # third-party Material Design Icons.
    notes = annotations()
    icons = glob_regex('edge-extension/icons/*.png')
    wrong = [rel for rel in tracked() if not reuse_skips(rel) and (annotated(rel, notes) or ('',))[0] == APACHE
             and not (rel.startswith(APACHE_PATHS) or rel == 'NOTICE' or icons.fullmatch(rel))]
    assert not wrong, wrong


def test_the_mpv_patch_has_mpvs_licences():
    """mpv's licence for each file a patch changes: the LGPL, and the GPL version 2 or later for DOCS/man
    (installer/licenses/mpv-Copyright.txt); libplacebo's (libplacebo-*.patch) and FFmpeg's (ffmpeg-*.patch, the
    LGPL files of libavcodec): the LGPL."""
    notes = annotations()
    patches = [rel for rel in tracked() if rel.startswith('installer/mpv-patches/') and rel.endswith('.patch')]
    assert patches
    copyright_text = (ROOT / 'installer/licenses/mpv-Copyright.txt').read_text(encoding='utf-8')
    assert re.search(r'^    DOCS/man/ +GPLv2\+$', copyright_text, re.M)
    for rel in patches:
        changed = re.findall(r'^\+\+\+ b/(\S+)', (ROOT / rel).read_text(encoding='utf-8'), re.M)
        mpv = not rel.split('/')[-1].startswith(('libplacebo-', 'ffmpeg-'))
        if rel.split('/')[-1].startswith('ffmpeg-'):
            assert all(p.startswith('libavcodec/') for p in changed), rel     # FFmpeg's LGPL code only
        want = {'LGPL-2.1-or-later'} | ({'GPL-2.0-or-later'} if mpv and any(p.startswith('DOCS/man/') for p in changed)
                                        else set())
        assert set(re.split(r'\s+AND\s+', annotated(rel, notes)[0])) == want, rel


def test_reuse_lint_passes():
    tracked()
    if importlib.util.find_spec('reuse') is None:
        pytest.skip('needs the reuse tool (pip install reuse; in the dev extra)')
    run = subprocess.run([sys.executable, '-m', 'reuse', '--root', str(ROOT), 'lint'], cwd=ROOT,
                         capture_output=True, text=True, encoding='utf-8', errors='replace')
    assert run.returncode == 0, run.stdout[-3000:] + run.stderr[-2000:]


def test_the_logo_is_not_licensed_and_the_docs_are_cc_by():
    notes = annotations()
    logo = (ROOT / 'LICENSES/LicenseRef-LuxAcris-Logo.txt').read_text(encoding='utf-8')
    logo = ' '.join(logo.split())       # the terms' words, whatever the line wrap
    assert 'trademarks of the Lux Acris authors' in logo and 'not licensed under' in logo and 'Creative Commons' in logo
    assert 'a modified version of it' in logo and 'not the official Lux Acris' in logo
    assert 'not cover the plain name "Lux Acris" written in text or code' in logo
    # The terms' scope: the Breakout mark and its renderings, the wordmark and the lockup; no other mark.
    assert ('the drawn Lux Acris logo (the Breakout mark and its renderings), the drawn wordmark and the lockup.'
            in logo), logo
    assert 'concept' not in logo.lower()
    for rel in ('luxacris/assets/breakout.svg', 'luxacris/assets/breakout.ico', 'edge-extension/icons/app-128.png',
                'docs/brand/svg/breakout-lockup-dark.svg', 'docs/brand/png/breakout-local-256.png',
                'site/breakout-lockup-dark.svg', 'site/breakout-16.png', 'site/breakout-32.png', 'site/breakout-256.png'):
        assert annotated(rel, notes)[0] == 'LicenseRef-LuxAcris-Logo', rel
    for rel in ('README.md', 'docs/user-guide.md', 'docs/plugins/restore.md', 'docs/user-guide/main-window.png',
                'site/index.html', 'site/hdr.html', 'site/404.html', 'site/style.css', 'site/player.jpg',
                'site/picture.jpg', 'site/post-processing.jpg', 'site/deband-original.jpg',
                'site/upscale-double-max.jpg',
                'site/sitemap.xml', 'site/robots.txt', 'site/llms.txt'):
        assert annotated(rel, notes)[0] == 'CC-BY-4.0', rel
    assert annotated('site/preview.jpg', notes)[0] == 'CC-BY-4.0 AND LicenseRef-LuxAcris-Logo'
    assert annotated('edge-extension/icons/play.png', notes)[0] == APACHE      # Material Design Icons


# A tag REUSE would read: 'SPDX-', a tag name and a colon. Ignore blocks between these markers (built,
# like the tags, so that this file holds none of its own).
STRAY_TAG = re.compile('SPDX-' + r'(License-Identifier|FileCopyrightText|SnippetBegin|SnippetCopyrightText)\s*:')
IGNORE_START, IGNORE_END = 'REUSE-' + 'IgnoreStart', 'REUSE-' + 'IgnoreEnd'


def test_no_spdx_tag_outside_a_header():
    # REUSE reads every tag line in a file as that file's licence, so a tag in code or prose would add
    # one (or an invalid expression). Tags stand only in headers or inside an ignore block; code builds
    # them (shader_write.SPDX_TAG). The third-party texts REUSE.toml overrides are not read.
    notes = annotations()
    wrong = []
    for rel in tracked():
        note = annotated(rel, notes)
        if reuse_skips(rel) or (note and note[1] == 'override'):
            continue
        try:
            lines = (ROOT / rel).read_text(encoding='utf-8').splitlines()
        except UnicodeDecodeError:
            continue        # binary
        ignoring = False
        for number, line in enumerate(lines, 1):
            ignoring = ignoring or IGNORE_START in line
            if not ignoring and number > HEADER_LINES and STRAY_TAG.search(line):
                wrong.append(f'{rel}:{number}: {line.strip()[:80]}')
            ignoring = ignoring and IGNORE_END not in line
        if ignoring:
            wrong.append(f'{rel}: ignore block not closed')
    assert not wrong, '\n'.join(wrong)


# Wording that offers a licence other than the GPL or Apache-2.0 (none may)
COMMERCIAL = (r'commercial licen[cs]e|dual[- ]licen[cs]|licen[cs]e (?:for|to permit) commercial use'
              r'|commercial[- ]use licen[cs]e|proprietary licen[cs]e')


def test_the_commercial_wording_pattern():
    for text in ('a commercial licence', 'dual-licensed', 'a licence for commercial use', 'a proprietary license',
                 'a commercial-use licence'):
        assert re.search(COMMERCIAL, text, re.I), text
    assert not re.search(COMMERCIAL, 'permissive; commercial use allowed', re.I)


def test_no_commercial_wording_and_only_our_own_licence_refs():
    # The GPL-3.0-only plugins carry that licence alone: no other licence wording, no other identifier.
    notes = annotations()
    wrong = []
    for rel in tracked():
        note = annotated(rel, notes)
        if (reuse_skips(rel) or rel.startswith('installer/licenses/') or (note and note[1] == 'override')
                or rel == 'tests/test_licence.py'):       # this file holds the patterns
            continue
        try:
            text = (ROOT / rel).read_text(encoding='utf-8')
        except UnicodeDecodeError:
            continue
        if re.search(COMMERCIAL, text, re.I):
            wrong.append(f'{rel}: commercial or dual-licence wording')
        refs = set(re.findall(r'LicenseRef-[A-Za-z0-9-]*[A-Za-z0-9]', text)) - {'LicenseRef-LuxAcris-Logo',
                                                                       'LicenseRef-Third-Party-Texts'}
        refs -= {'LicenseRef-Qt-Commercial', 'LicenseRef-InnoSetup'}       # third parties' own (docs/dev/third-party.md)
        if refs:
            wrong.append(f'{rel}: {sorted(refs)}')
    assert not wrong, '\n'.join(wrong)


def test_the_gpl_only_plugins_are_gpl_3_only_and_nothing_else_is():
    notes = annotations()
    gpl_only = 0
    for rel in tracked():
        if reuse_skips(rel):
            continue
        expr = own_header(rel)[0] if Path(rel).suffix in COMMENTED else (annotated(rel, notes) or ('',))[0]
        if rel.startswith(GPL_ONLY_PATHS):
            gpl_only += 1
            assert expr == ours(rel) and own_header(rel)[1] == (Path(rel).suffix in COMMENTED), rel
        else:
            assert GPL_ONLY not in (expr or ''), rel
    assert gpl_only > 20


def test_notice_lists_every_apache_path():
    # Apache-2.0 section 4(d): NOTICE goes with the Apache-2.0 parts, so it names each of them.
    text = (ROOT / 'NOTICE').read_text(encoding='utf-8')
    listed = re.findall(r'^  (\S+)\s{2,}', text, re.M)
    assert sorted(listed) == sorted(APACHE_PATHS)
    assert all((ROOT / path).exists() for path in listed)
    assert re.match(r'Lux Acris Restore, Double, Sharpen and Dither\nCopyright 2026 The Lux Acris authors <\S+@\S+>\n', text)


def test_the_contact_address_is_only_in_notice_and_the_source_offer():
    address = re.search(r'<(\S+@\S+)>', (ROOT / 'NOTICE').read_text(encoding='utf-8'))[1]
    found = []
    for rel in tracked():
        try:
            if address in (ROOT / rel).read_text(encoding='utf-8'):
                found.append(rel)
        except UnicodeDecodeError:
            continue
    assert sorted(found) == ['NOTICE', 'installer/mpv-source-offer.txt', 'installer/shader-pack-source-offer.txt',
                            'installer/source-offer.txt']


def test_package_metadata_names_the_licences():
    """The wheel's licences: the code's, and the logo's terms for luxacris/assets (package-data)."""
    with open(ROOT / 'pyproject.toml', 'rb') as file:
        project = tomllib.load(file)['project']
    assert project['license'] == 'GPL-3.0-or-later AND GPL-3.0-only AND Apache-2.0 AND LicenseRef-LuxAcris-Logo'
    assert project['license-files'] == ['LICENSES/GPL-3.0-or-later.txt', 'LICENSES/GPL-3.0-only.txt',
                                        'LICENSES/Apache-2.0.txt', 'NOTICE', 'LICENSES/LicenseRef-LuxAcris-Logo.txt']


def test_package_metadata_covers_the_data_files_licences():
    """Each file of luxacris/ the wheel carries beside the code: its licence (REUSE.toml's, else the
    package's) is in the metadata's expression, and its text in license-files."""
    with open(ROOT / 'pyproject.toml', 'rb') as file:
        project = tomllib.load(file)['project']
    named = set(re.split(r'\s+AND\s+', project['license']))
    notes = annotations()
    data = [rel for rel in tracked() if rel.startswith('luxacris/') and not rel.endswith('.py')]
    assert data
    used = {i for rel in data for i in re.split(r'\s+(?:AND|OR|WITH)\s+', (annotated(rel, notes) or (GPL,))[0])}
    assert used - named == set()
    assert {f'LICENSES/{i}.txt' for i in used} <= set(project['license-files'])


# --- Apache-2.0 code imports no GPL code ---

def _module_file(parts):
    """luxacris/a/b.py or luxacris/a/b/__init__.py for ('luxacris', 'a', 'b'), else None."""
    base = ROOT.joinpath(*parts)
    for path in (base.with_suffix('.py'), base / '__init__.py'):
        if path.is_file():
            return path
    return None


def _imported_files(path):
    """Every luxacris file a module's imports run, the lazy ones inside functions included: the module
    named, a submodule named in a from-import, and the packages above them."""
    package = list(path.relative_to(ROOT).with_suffix('').parts[:-1])
    found = set()

    def add(parts, names=()):
        for depth in range(2, len(parts) + 1):          # the packages that run on the way
            hit = _module_file(parts[:depth])
            if hit:
                found.add(hit)
        for name in names:
            hit = _module_file([*parts, name])
            if hit:
                found.add(hit)

    for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split('.')[0] == 'luxacris':
                    add(alias.name.split('.'))
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = package[:len(package) - node.level + 1]
                parts = [*base, *(node.module.split('.') if node.module else [])]
            elif node.module and node.module.split('.')[0] == 'luxacris':
                parts = node.module.split('.')
            else:
                continue
            add(parts, [alias.name for alias in node.names])
    found.discard(path)
    return found


def _dynamic_imports(path):
    """The first argument, as written, of each importlib.import_module or __import__ call."""
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
        if isinstance(node, ast.Call):
            name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, 'id', None)
            if name in ('import_module', '__import__'):
                found.add(ast.unparse(node.args[0]) if node.args else '')
    return found


def test_the_package_root_runs_no_code():
    # Every import of luxacris.* runs luxacris/__init__.py: Apache-2.0 and a docstring only, so that the
    # Apache-2.0 parts run nothing else through it.
    body = ast.parse((ROOT / 'luxacris/__init__.py').read_text(encoding='utf-8')).body
    assert all(isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant) for n in body), body
    assert ours('luxacris/__init__.py') == APACHE


def test_apache_modules_import_no_gpl_module():
    """Restore, Double, Sharpen and Dither stand alone under Apache-2.0: every luxacris module their
    files import, top-level or in a function, is Apache-2.0 too, and none imports by a computed name."""
    wrong = []
    modules = [p for p in sorted((ROOT / 'luxacris').rglob('*.py')) if ours(p.relative_to(ROOT).as_posix()) == APACHE]
    assert len(modules) > 15
    for path in modules:
        rel = path.relative_to(ROOT).as_posix()
        for target in sorted(_imported_files(path)):
            licence = ours(target.relative_to(ROOT).as_posix())
            if licence != APACHE:
                wrong.append(f'{rel} imports {target.relative_to(ROOT).as_posix()} ({licence})')
        wrong += [f'{rel} imports by name: {call}' for call in sorted(_dynamic_imports(path))]
    assert not wrong, '\n'.join(wrong)


APACHE_SCRIPTS = [rel for rel in APACHE_PATHS if rel.endswith('.js')]
# What would bring another file's code into a browser script: a module import (static or dynamic), require,
# importScripts, or a global that another of the extension's scripts defines (globalThis.LuxAcris<Name>)
_JS_IMPORT = re.compile(r'(?m)^\s*import\b|\bimport\s*\(|\brequire\s*\(|\bimportScripts\s*\(|^\s*export\s+.*\bfrom\b')
_JS_GLOBAL = re.compile(r'\bLuxAcris[A-Z]\w*')


def js_problems(text, own):
    """What in an Apache-2.0 browser script could pull in GPL code: imports, and LuxAcris globals not its own."""
    found = [f'imports: {m.group().strip()}' for m in _JS_IMPORT.finditer(text)]
    return found + sorted({f'uses {name}' for name in _JS_GLOBAL.findall(text) if name != own})


def test_apache_browser_scripts_import_nothing():
    """The Apache-2.0 browser scripts (Restore's, Double's and Sharpen's WebGPU passes) stand alone: no
    import of any kind, and no global but their own; content.js, under the GPL, calls them."""
    assert APACHE_SCRIPTS == ['edge-extension/processing/restore.js', 'edge-extension/processing/double.js',
                              'edge-extension/processing/sharpen.js']
    owns = {'edge-extension/processing/restore.js': 'LuxAcrisRestore',
            'edge-extension/processing/double.js': 'LuxAcrisDouble',
            'edge-extension/processing/sharpen.js': 'LuxAcrisSharpen'}
    wrong = []
    for rel in APACHE_SCRIPTS:
        text = (ROOT / rel).read_text(encoding='utf-8')
        assert f'globalThis.{owns[rel]}' in text, rel
        wrong += [f'{rel} {problem}' for problem in js_problems(text, owns[rel])]
    assert not wrong, '\n'.join(wrong)


@pytest.mark.parametrize('line', ["import { x } from './chain.js';", "const m = await import('./logic.js');",
                                  "importScripts('sites.js');", "const s = require('./shared');",
                                  "export { a } from './a.js';", 'const d = globalThis.LuxAcrisDeband;'])
def test_the_browser_script_check_sees_each_route(line):
    assert js_problems(f'globalThis.LuxAcrisRestore = 1;\n{line}\n', 'LuxAcrisRestore')


def test_the_import_graph_sees_lazy_relative_and_dynamic_imports(tmp_path):
    # The checker itself: a relative from-import in a function, of a submodule and of a name. matrix_cores
    # (GPL-3.0-or-later: the player probes the GPU through it) imports display_probe in a function.
    files = _imported_files(ROOT / 'luxacris/matrix_cores.py') | _imported_files(ROOT / 'luxacris/rca/mma.py')
    rels = {f.relative_to(ROOT).as_posix() for f in files}
    assert {'luxacris/display_probe.py', 'luxacris/gpu_context.py', 'luxacris/doubler/glsl.py',
            'luxacris/doubler/__init__.py', 'luxacris/doubler/shader.py', 'luxacris/rca/glsl.py'} <= rels, rels
    assert ours('luxacris/matrix_cores.py') == GPL
    probe = tmp_path / 'probe.py'
    probe.write_text("import importlib\nimportlib.import_module('luxacris.app')\n__import__(NAME)\n", encoding='utf-8')
    assert _dynamic_imports(probe) == {"'luxacris.app'", 'NAME'}


# --- The generated shaders ---

def test_the_generators_share_the_licence_lines():
    assert SHADER_LICENCE == (licence_line(APACHE), f'// {COPYRIGHT}')
    assert dither.LICENCE == sharpen.LICENCE == ''.join(line + '\n' for line in SHADER_LICENCE)
    assert licence_line(GPL, '#') == '# ' + SPDX_TAG + ' GPL-3.0-or-later'


FHD = {'w': 1920, 'h': 1080, 'pixelformat': 'yuv420p', 'gamma': 'bt.1886'}


@pytest.mark.parametrize('generate', [
    lambda: rca.generate(1280, 720),
    lambda: rca.generate(1280, 720, mma=True),
    lambda: doubler.generate(doubler.video_format(FHD), 'clean'),
    lambda: doubler.generate(doubler.video_format(FHD), 'clean', mma=True),
    lambda: dither.generate(8),
    lambda: sharpen.generate(trc='sdr'),
], ids=['restore', 'restore-mma', 'double', 'double-mma', 'dither', 'sharpen'])
def test_apache_shaders_start_with_their_licence_lines(generate):
    # mpv and libplacebo skip comments before the first //! directive, so the header never becomes
    # part of a pass.
    header = ''.join(line + '\n' for line in SHADER_LICENCE)
    assert generate().startswith(header) and '//!' not in header


SOURCE_LINE = '// Source code: Lux Acris, see its LuxAcris-SOURCE-OFFER.txt'


def test_the_gpl_only_plugins_shaders_carry_plain_gpl():
    gpl = licence_line(GPL_ONLY)
    # Title, licence, copyright and where the source is: nothing else before the interface fields.
    texts = [pmp.generate(1280, 720), pmp.bundle(((1280, 720),), bits=10),
             downscale.generate('pq'), upscale.generate(), motion.generate(1920, 1080)]
    texts += [denoise.generate(1920, 1080, strength=strength) for strength in denoise.STRENGTHS]
    texts += [chroma.generate(where, double) for where in chroma.SITINGS for double in (None, chroma.Double(1920, 1080, 1.6))]
    for text in texts:
        assert text.splitlines()[1:4] == [gpl, f'// {COPYRIGHT}', SOURCE_LINE]
        assert 'LicenseRef' not in text and 'ommercial' not in text


def extension_licences():
    sys.path.insert(0, str(ROOT / 'scripts'))
    try:
        import extension_licences
    finally:
        sys.path.remove(str(ROOT / 'scripts'))
    return extension_licences


def extension_files():
    """{path in the extension folder: its licence expression}, by its own SPDX lines or REUSE.toml."""
    notes = annotations()
    return {rel.removeprefix('edge-extension/'): own_header(rel)[0] or (annotated(rel, notes) or (GPL,))[0]
            for rel in tracked() if rel.startswith('edge-extension/') and not reuse_skips(rel)}


def test_the_extension_carries_every_licence_text_its_files_use():
    """The extension's folder, wherever it ships (scripts/extension_licences.py: the install, the release's zip,
    the Firefox build), holds the text of each licence its files have, by their own SPDX lines or REUSE.toml
    (icons/LICENSE.txt is the icons' own text), at LICENSES/<id>.txt, and NOTICE for its Apache-2.0 files."""
    texts = extension_licences().TEXTS
    used = set()
    for expr in extension_files().values():
        used |= set(re.split(r'\s+(?:AND|OR|WITH)\s+', expr.strip('()')))
    assert {'GPL-3.0-or-later', 'GPL-3.0-only', 'Apache-2.0', 'CC-BY-4.0', 'LicenseRef-LuxAcris-Logo'} <= used
    assert {f'LICENSES/{i}.txt' for i in used} <= set(texts)
    assert all(texts[f'LICENSES/{i}.txt'] == f'LICENSES/{i}.txt' for i in used)
    assert texts['NOTICE'] == 'NOTICE'
    assert not set(texts) & set(extension_files())             # no text takes the place of one of its files


def test_a_file_of_the_extension_s_own_where_a_text_goes_is_a_clash_in_any_case():
    """Windows' file systems ignore case: an extension file 'notice' would be replaced by NOTICE; a file named
    LICENSES would stop the texts' folder, a folder named NOTICE the NOTICE file."""
    clashes = extension_licences().clashes
    assert clashes(['manifest.json', 'icons/app-16.png', 'LICENSES/MIT.txt', 'processing/NOTICE', 'NOTICES/a',
                    'icons/NOTICE/a']) == []
    assert clashes(['NOTICE', 'notice', 'licenses\\apache-2.0.txt', 'LICENSES', 'Licenses', 'Notice/a',
                    'LICENSES/GPL-3.0-or-later.txt/a']) == \
        ['LICENSES', 'LICENSES/GPL-3.0-or-later.txt/a', 'Licenses', 'NOTICE', 'Notice/a', 'licenses/apache-2.0.txt',
         'notice']


def test_the_extension_s_readme_and_notice_name_each_file_not_under_the_gpl_or_later():
    """The zip's README (installer/extension-readme.txt) names each of the extension's files under another
    licence than GPL-3.0-or-later with that licence's text in the folder, and NOTICE names each Apache-2.0 one."""
    readme = ' '.join((ROOT / 'installer/extension-readme.txt').read_text(encoding='utf-8').split())
    notice = (ROOT / 'NOTICE').read_text(encoding='utf-8')
    others = {rel: expr for rel, expr in extension_files().items()
              if expr != GPL and rel.startswith('processing/')}
    assert set(others) == {'processing/restore.js', 'processing/double.js', 'processing/sharpen.js',
                           'processing/deband.js', 'processing/upscale.js', 'processing/downscale.js',
                           'processing/denoise.js'}
    for rel, expr in others.items():
        assert rel in readme, rel
        assert f'extension/LICENSES/{expr}.txt' in readme, expr
        if expr == APACHE:
            assert f'edge-extension/{rel}' in notice, rel
    assert 'extension/NOTICE' in readme
