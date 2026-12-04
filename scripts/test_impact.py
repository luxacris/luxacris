# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Which real-GPU test files a change needs: the gate's selection (docs/dev/testing.md).

    python scripts/test_impact.py main..HEAD            # the files, one per line, or "full"
    python scripts/test_impact.py main..HEAD --explain  # and why each was chosen

Rules, in order, for each changed file:

1. Shared code (FULL) picks the whole tier: the fixtures, the backend, the player windows, the
   shaders and mpv scripts, the config. A change there can break any real-GPU test.
2. A product module picks the tier files that import it directly (the test file or a test helper or
   test module it imports; imports are not followed into luxacris, where app.py imports nearly
   everything), plus the reviewed MAP below. A data file inside a package counts as its package.
3. A product module that neither rule reaches picks the whole tier: an unknown change is not a free
   pass.
4. A test file or test helper picks itself and the tier files that import it; a script picks the
   tier files that name it. EXTENSION_MAP selects browser checks for extension changes, and
   GAMES_MAP selects the games add-on's GPU tests.
5. Test data (any other file under tests/: golden references, fixtures, nets) picks the tier files
   that name it, or its nearest folder they name (names_data, with the helpers they import); data that
   no tier file names picks the whole tier.
6. Docs (docs/, *.md) pick nothing; any other file (LuxAcris.cmd, run.ps1, installer/) picks the
   tier files that name it.

With a base commit instead of a range, the working tree's changes count, new files not yet added
among them. Then a tier file that names a picked file (test_hdr_hidden_desktop runs nodes of other
files) is picked too. Integration files carry pytest.mark.integration (tests/conftest.py);
hidden-desktop files call tests/hidden_desktop.py's run (hidden_desktop_files), except ROUTINE_RUNNERS, which
call it only to check the runner. Keep MAP in step when a
feature gets a new real-GPU test file.
"""
import argparse
import ast
import fnmatch
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / 'tests'

# A change here can break any real-GPU test: the whole tier runs. Reviewed list; keep it short.
FULL = (
    'tests/conftest.py', 'tests/hidden_desktop.py', 'pyproject.toml',
    'luxacris/__init__.py', 'luxacris/backend.py', 'luxacris/app.py', 'luxacris/local_app.py', 'luxacris/player_ui.py',
    'luxacris/config.py', 'luxacris/gpu_api.py', 'luxacris/shader_warmup.py', 'luxacris/matrix_cores.py',
    'luxacris/gpu_context.py', 'luxacris/plugin_shaders.py',   # gpu_api's contexts; app's pass names (SHADER_NAMES)
    'luxacris/shaders/*', 'luxacris/mpv_scripts/*',
    # PlayerWindow's parts (app.py's mixins): the player window, like app.py
    'luxacris/player_controls.py', 'luxacris/player_display.py', 'luxacris/player_events.py', 'luxacris/player_failures.py',
    'luxacris/player_fit.py', 'luxacris/player_info.py', 'luxacris/player_motion.py', 'luxacris/player_passes.py',
    'luxacris/player_picture.py', 'luxacris/player_prepare.py', 'luxacris/player_rate.py', 'luxacris/player_shaders.py',
    'luxacris/player_source.py', 'luxacris/player_stages.py', 'luxacris/player_subtitles.py',
)
# The hidden-desktop tier (LUXACRIS_HIDDEN_DESKTOP_TESTS=1): chosen the same way, listed apart. Its files are
# the test files that run on a hidden desktop (they call tests/hidden_desktop.py's run), found by their text.
# A file that imports only its helpers (desktop_names, off_the_input_desktop) runs nothing there: a routine file.
# So is one that calls run only to check the runner itself, with commands that make no window (ROUTINE_RUNNERS).
def _text(path):
    try:
        return Path(path).read_text(encoding='utf-8')
    except (OSError, UnicodeDecodeError):
        return ''


HIDDEN_RUN = re.compile(r'^\s*from hidden_desktop import (?:\([^)]*|[^\n]*)\brun\b|\bhidden_desktop\.run\(', re.M)


ROUTINE_RUNNERS = ('test_safety_fixtures.py',)


def hidden_desktop_files():
    """The hidden-desktop tier's files, by name."""
    return tuple(sorted(p.name for p in TESTS.glob('test_*.py')
                        if p.name not in ROUTINE_RUNNERS and HIDDEN_RUN.search(_text(p))))


HIDDEN_DESKTOP = hidden_desktop_files()
LOCAL = '@local'    # the local player's real-GPU files: those importing local_fixtures or luxacris.local_app

# Product modules the tier files reach through the player rather than by import. Reviewed by hand
# (which files exercise the feature); a glob matches data files too.
_SHARPEN = ('test_doubler_player.py', 'test_downscale.py', 'test_picture_status_mpv.py', 'test_player.py',
            'test_youtube_parity.py')
_DITHER = ('test_dither_player.py', 'test_doubler_player.py', 'test_downscale.py', 'test_player.py',
           'test_rca_player.py', 'test_youtube_parity.py')
_DEBAND = ('test_browser_processing_gpu.py', 'test_d3d11_first_frame.py', 'test_deband_sizes_mpv.py',
           'test_picture_status_mpv.py', 'test_pmp_player.py', 'test_reshade_addon_gpu.py')
_BROWSER = ('test_browser_processing_gpu.py',)
_DOWNSCALE = ('test_downscale.py', 'test_overlay_audit_mpv.py', 'test_picture_status_mpv.py', 'test_doubler_rescale_gpu.py')
_UPSCALE = ('test_upscale.py', 'test_golden_frames.py', 'test_doubler_rescale_gpu.py')
_MOTION = ('test_motion_mpv.py',)
# The shader pack for other mpv players runs each generator's text in a plain mpv (scripts/build_shader_pack.py)
_PACK = ('test_shader_pack_mpv.py',)
MAP = {
    'luxacris/sharpen.py': _SHARPEN + _PACK + _BROWSER,
    'luxacris/dither.py': _DITHER + _PACK,
    'luxacris/pmp_deband/*': _DEBAND + _PACK,
    # the decoded formats Deband, Double and Denoise run on
    'luxacris/pixel_formats.py': _DEBAND + ('test_doubler_padded.py', 'test_doubler_player.py', 'test_denoise_player.py'),
    'luxacris/downscale.py': _DOWNSCALE + _PACK,
    'luxacris/upscale.py': _UPSCALE + _PACK,
    'luxacris/motion.py': _MOTION,
    # files written whole: the tier files whose runs write through it (shaders, the add-on's cache, the
    # preparation record, the cost cache, the warm-up record); its own tests are routine
    'luxacris/atomic_file.py': ('test_pmp_player.py', 'test_reshade_addon_gpu.py', 'test_prepare_mpv.py',
                                'test_quality_tiers_mpv.py', 'test_shader_warmup.py'),
    'luxacris/shader_write.py': _SHARPEN + _DITHER + _DEBAND + _DOWNSCALE + _UPSCALE + ('test_denoise_player.py',) + _MOTION
                               + _PACK,
    # the forms before the film grain and after a Dolby Vision full enhancement layer, which the player writes
    'luxacris/shader_forms.py': ('test_denoise_player.py', 'test_dv_containers_mpv.py',
                                 'test_dv_enhancement_layer_mpv.py', 'test_pmp_player.py', 'test_rca_player.py'),
    'luxacris/doubler/*': ('test_doubler_padded.py', 'test_doubler_player.py', 'test_doubler_seek.py',
                        'test_overlay_audit_mpv.py', 'test_picture_status_mpv.py', 'test_rca_mma.py',
                        'test_doubler_desktop.py', 'test_browser_processing_gpu.py') + _PACK,
    'luxacris/browser_shaders.py': _BROWSER,
    'luxacris/web_*.py': _BROWSER,
    'luxacris/rca/*': ('test_browser_processing_gpu.py', 'test_doubler_player.py', 'test_gpu_api_mpv.py', 'test_picture_status_mpv.py', 'test_player.py',
                    'test_rca_mma.py', 'test_rca_mma_player.py', 'test_rca_player.py', 'test_shader_warmup.py',
                    'test_local_integration.py', 'test_local_view_integration.py', 'test_seek_responsiveness.py',
                    'test_d3d11_first_frame.py') + _PACK,
    'luxacris/hook_gate.py': ('test_denoise_player.py', 'test_doubler_padded.py', 'test_rca_mma.py', 'test_rca_player.py',
                           'test_shader_warmup.py') + _PACK,
    'luxacris/denoise.py': ('test_denoise_player.py', 'test_denoise_warmup.py', 'test_golden_frames.py',
                         'test_shader_warmup.py') + _PACK,
    'luxacris/picture_status.py': ('test_doubler_player.py', 'test_menu_values_mpv.py', 'test_overlay_audit_mpv.py',
                                'test_picture_status_mpv.py', 'test_upscale.py', 'test_youtube_parity.py'),
    'luxacris/local_*.py': (LOCAL,),
    'luxacris/preview_popup.py': (LOCAL,),
    'luxacris/view_math.py': (LOCAL,),
    'luxacris/win_*.py': (LOCAL,),
    'luxacris/subtitles.py': (LOCAL, 'test_player.py', 'test_youtube_parity.py'),
    'luxacris/chapters.py': (LOCAL, 'test_player.py'),
    'luxacris/storyboards.py': ('test_previews_mpv.py', 'test_player.py'),
    # the header read before loadfile (design 11.21)
    'luxacris/media_colour.py': ('test_hdr_first_frames_mpv.py', 'test_menu_values_mpv.py', 'test_sdr_to_hdr_mpv.py'),
    'luxacris/__main__.py': ('test_launcher_scripts.py', 'test_native_launcher.py'),
    # the update folders' state and lock (yt-dlp, mpv, Deno, new versions); the updaters' real-mpv tests, and
    # the local player's, which reach it through ytdlp.resolve (selected_extractor)
    'luxacris/component_updates.py': ('test_mpv_updates_mpv.py', 'test_local_ytdlp_mpv.py',
                                      'test_local_addresses_mpv.py', 'test_local_integration.py'),
}
# The toolbar and worker run in both checks. The processing scripts run on local pages,
# and the YouTube content scripts control the desktop player.
_PAGES = ('test_extension_pages.py',)
_HANDOFF = ('test_extension_youtube.py',)
EXTENSION_MAP = {
    'edge-extension/processing/*': _BROWSER + _PAGES,
    **{f'edge-extension/{name}': _PAGES + _HANDOFF for name in
       ('manifest.json', 'background.js', 'popup.html', 'popup.js', 'shared.js')},
    **{f'edge-extension/{name}': _HANDOFF for name in
       ('content.js', 'player-controls.js', 'overlay.js', 'seek-preview.js')},
}
# Deband's ReShade add-on for games (C# and IL, built by scripts/build_reshade_addon.py).
GAMES_MAP = {'games/reshade/*': ('test_reshade_addon_gpu.py',)}
INTEGRATION_MARK = re.compile(r'mark\.integration\b')


def changed(spec):
    """Paths (posix, from the root) that differ in `spec` (a git range, or a base commit: then the working tree's
    changes, new files not yet added among them)."""
    def git(*args):
        out = subprocess.run(['git', *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout
        return [line.strip() for line in out.splitlines() if line.strip()]
    paths = git('diff', '--name-only', spec)
    if '..' not in spec:
        paths += [p for p in git('ls-files', '--others', '--exclude-standard') if p not in paths]
    return paths


def module_file(name):
    """luxacris.x.y / test_x / local_fixtures as a file under the root, or None."""
    parts = name.split('.')
    if parts[0] == 'luxacris':
        base = ROOT.joinpath(*parts)
    elif len(parts) == 1 and (TESTS / f'{name}.py').is_file():
        return TESTS / f'{name}.py'
    else:
        return None
    if base.with_suffix('.py').is_file():
        return base.with_suffix('.py')
    if (base / '__init__.py').is_file():
        return base / '__init__.py'
    return None


def imports(path):
    """Local files `path` imports anywhere in it (luxacris modules, test helpers, other test files)."""
    try:
        tree = ast.parse(path.read_text(encoding='utf-8'))
    except (SyntaxError, UnicodeDecodeError, OSError):
        return set()
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and not node.level:
            names.add(node.module or '')
            names.update(f'{node.module}.{alias.name}' for alias in node.names)
        elif isinstance(node, ast.Call) and getattr(node.func, 'id', None) == '__import__' and node.args \
                and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
            names.add(node.args[0].value)
    files = set()
    for name in names:
        parts = name.split('.')
        for k in range(len(parts), 0, -1):          # luxacris.doubler.glsl -> the module, else its package
            found = module_file('.'.join(parts[:k]))
            if found:
                if found != ROOT / 'luxacris' / '__init__.py' or k == len(parts):
                    files.add(found)                # `from luxacris import x` is x, not the package
                break
    return files


def test_deps(test):
    """What a tier file depends on: the test files and helpers it imports (followed through other test
    files), and the product modules that it or a helper (local_fixtures, disc_fixtures) imports. Product
    imports of other test modules are not followed: a file borrows a helper from them, not their scope."""
    files, todo = set(), [test]
    while todo:
        current = todo.pop()
        for f in imports(current):
            if f.parent == TESTS and f.name in ('conftest.py', 'hidden_desktop.py'):
                continue                            # in FULL: any change there runs the whole tier
            if f.parent == TESTS and f not in files and f != test:
                files.add(f)
                todo.append(f)
    product = set()
    for f in [test] + [f for f in files if not f.name.startswith('test_')]:
        product |= {m for m in imports(f) if m.parent != TESTS}
    return files | product


def tier_files():
    """(integration test files, hidden-desktop test files), by name."""
    marked = {p.name for p in TESTS.glob('test_*.py') if INTEGRATION_MARK.search(p.read_text(encoding='utf-8'))}
    for p in TESTS.glob('test_*.py'):                # a module that imports its pytestmark from a marked one
        text = p.read_text(encoding='utf-8')
        for m in re.finditer(r'^from (test_\w+) import [^\n]*\bpytestmark\b', text, re.M):
            if f'{m.group(1)}.py' in marked:
                marked.add(p.name)
    return sorted(marked), list(hidden_desktop_files())


def owner(path):
    """A data file inside luxacris counts as a change to the package that holds it."""
    p = ROOT / path
    if p.suffix == '.py' or 'luxacris' not in p.parts:
        return p
    folder = p.parent
    while folder != ROOT and not (folder / '__init__.py').is_file():
        folder = folder.parent
    return folder / '__init__.py' if folder != ROOT else p


def names_script(text, path):
    """Does a test file's text name scripts/x.py (by path, file name, or `from scripts import x`)?"""
    stem = Path(path).stem
    return path in text or Path(path).name in text or bool(
        re.search(rf'^\s*from scripts import [^\n]*\b{re.escape(stem)}\b', text, re.M))


GENERIC_DATA = ('data', 'fixtures')


def names_data(path, texts):
    """(tier files, folder) for a data file under tests/: the files whose text names its path, else its nearest
    folder that one names (by path, 'data/golden', or by each of its parts quoted, 'doubler_nets'). ([], '')
    when none does."""
    parts = Path(path).parts[1:]                     # below tests/
    for k in range(len(parts), 0, -1):
        needle = parts[:k]
        if k == 1 and len(parts) > 1 and needle[0] in GENERIC_DATA:
            break                                    # 'data' alone names nothing in particular
        joined = '/'.join(needle)

        def named(text):
            return joined in text or joined.replace('/', '\\\\') in text or \
                all(f"'{p}'" in text or f'"{p}"' in text for p in needle)
        found = sorted(n for n, text in texts.items() if named(text))
        if found:
            return found, f'tests/{joined}'
    return [], ''


def select(paths):
    """('full', {'*': reason}) or (set of test file names, {name: reason})."""
    for path in paths:
        if any(fnmatch.fnmatch(path, pattern) for pattern in FULL):
            return 'full', {'*': f'{path} is shared code'}
    integration, hidden = tier_files()
    tier = integration + hidden
    deps = {name: test_deps(TESTS / name) for name in tier}
    texts = {name: (TESTS / name).read_text(encoding='utf-8') for name in tier}
    # a tier file and the test helpers it imports name the data they read (local_fixtures: the fixtures)
    data_texts = {name: '\n'.join([texts[name]] + [_text(f) for f in deps[name] if f.parent == TESTS])
                  for name in tier}
    local = {name for name in tier if TESTS / 'local_fixtures.py' in deps[name]
             or ROOT / 'luxacris' / 'local_app.py' in deps[name]}
    chosen = {}

    def pick(names, reason):
        for name in names:
            for n in (sorted(local) if name == LOCAL else [name]):
                if n in tier:
                    chosen.setdefault(n, reason)

    for path in paths:
        target = owner(path)
        if target.suffix == '.py' and target.parent == TESTS:
            pick([target.name] if target.name in tier else [], 'changed')
            pick([n for n in tier if target in deps[n]], f'imports {path}')
        elif path.startswith('edge-extension/'):
            pick([n for pattern, names in EXTENSION_MAP.items() if fnmatch.fnmatch(path, pattern) for n in names],
                 f'EXTENSION_MAP covers {path}')
        elif path.startswith('games/'):
            pick([n for pattern, names in GAMES_MAP.items() if fnmatch.fnmatch(path, pattern) for n in names],
                 f'GAMES_MAP covers {path}')
        elif path.startswith('scripts/'):
            pick([n for n in tier if names_script(texts[n], path)], f'names {path}')
        elif path.startswith('tests/'):              # test data: references, fixtures, nets, test pages
            named, folder = names_data(path, data_texts)
            if named:
                pick(named, f'names {folder}')
            elif not names_data(path, {p.name: _text(p) for p in TESTS.glob('*.py')})[0]:
                return 'full', {'*': f'{path}: test data that no test file names'}
            # else: data of routine tests only, which every gate runs
        elif path.startswith('luxacris/'):
            if target == ROOT / 'luxacris' / '__init__.py':
                return 'full', {'*': f'{path} belongs to no subpackage of luxacris'}
            direct = [n for n in tier if target in deps[n]]
            mapped = [n for pattern, names in MAP.items() if fnmatch.fnmatch(path, pattern) for n in names]
            if not direct and not mapped:
                return 'full', {'*': f'{path}: no real-GPU test imports it and MAP has no entry'}
            pick(direct, f'imports {path}')
            pick(mapped, f'MAP covers {path}')
        elif not (path.startswith('docs/') or path.endswith('.md')):
            # launchers and other files of the tree (LuxAcris.cmd, run.ps1, installer/): the files that name them
            pick([n for n in tier if path in texts[n] or Path(path).name in texts[n]], f'names {path}')
    for name in tier:                                # a file that runs nodes of a picked file
        if name not in chosen:
            ran = [n for n in list(chosen) if f'tests/{n}' in texts[name]]
            if ran:
                chosen[name] = f'runs tests of {ran[0]}'
    return set(chosen), chosen


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('range', help='git range (main..HEAD) or base commit')
    parser.add_argument('--explain', action='store_true')
    args = parser.parse_args(argv)
    picked, why = select(changed(args.range))
    if picked == 'full':
        print('full')
        if args.explain:
            print(f"  {why['*']}", file=sys.stderr)
        return 0
    _, hidden = tier_files()
    for name in sorted(picked):
        line = f'tests/{name}' + ('  (hidden desktop)' if name in hidden else '')
        print(line + (f'  # {why[name]}' if args.explain else ''))
    return 0


if __name__ == '__main__':
    sys.exit(main())
