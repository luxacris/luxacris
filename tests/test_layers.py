# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The product's layers and the direction of their imports (docs/dev/architecture.md, "Layers").

Every import is read with ast, without running a module: top-level and in-function imports alike,
imports under `if TYPE_CHECKING:` too (they count as real imports), and `importlib.import_module` /
`__import__` calls with a constant name (an alias of import_module and __import__'s fromlist
included), and `runpy.run_module` the same way. Loading code by path or from a string (runpy.run_path,
importlib.util's spec_from_file_location, module_from_spec, exec_module and the file loaders, pkgutil's
resolve_name, exec, eval, by name or through builtins) counts as an import by a computed name; exec or eval
passed around or fetched with getattr counts as an indirect use. The tests fail on
- an import of a higher layer, or of a layer beside one's own (nothing below the browser, games
  and installer layers imports them);
- Qt, mpv or torch in the shader layer, and Qt in core;
- in the shader layer, a process or native code by any route the reader knows: subprocess, multiprocessing,
  ctypes, _ctypes, cffi, _winapi, _posixsubprocess, pty, runpy and webbrowser imports, os's process functions
  (system, startfile, popen, the exec and spawn families, fork, posix_spawn), os.add_dll_directory,
  concurrent.futures' process pool and asyncio's process functions;
- an outside package a layer does not list in OUTSIDE (the standard library is always allowed);
- a product module importing non-product code (the scripts/ beyond the product scripts listed here,
  the tests) or torch;
- an import cycle between the units of the shader and core layers;
- a product module that no layer lists: a new module is placed in a layer here, by hand;
- an import by a computed name not listed in DYNAMIC, or import_module / __import__ / run_module used
  other than by a direct call (passed around, or fetched with getattr by name, it could import anything
  unseen).
What it does not follow (accepted limits of a reader of the source): an importer reached through a module's
__dict__, vars() or sys.modules, exec or eval looked up by key (__builtins__["exec"]), builtins replaced at run
time, and native code loaded by a module outside the product.

A unit is a top-level module or package of luxacris (`rca` is luxacris/rca/ and everything in it).
"""
import ast
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / 'luxacris'

# The layers, lowest first. luxacris's units by name; scripts and the installer by path.
LAYERS = {
    # The shader generators and what they share; no Qt, no mpv, no torch.
    'shaders': {'__init__', 'atomic_file', 'chroma', 'denoise', 'dither', 'doubler', 'gpu_context', 'hook_gate', 'motion',
                'downscale', 'levels', 'pixel_formats', 'plugin_shaders', 'pmp_deband', 'rca', 'room', 'shader_forms',
                'shader_names', 'shader_write', 'sharpen', 'upscale'},
    # What both players and the tools share, without Qt: the display, the GPU, the picture's status,
    # Fit to this GPU, presets, user shaders' rules, media facts.
    'core': {'app_ids', 'firefox_release', 'chapters', 'child_jobs', 'design_tokens', 'display_hdr', 'display_menu', 'display_mode', 'display_output',
             'display_probe', 'enhancement_layer', 'gpu_api', 'local_library', 'local_sdr', 'local_tone',
             'manifests', 'matrix_cores', 'media_colour', 'motion_rate', 'mpv_build', 'mpv_probe', 'openpgp',
             'picture_rate',
             'picture_status', 'preset_menu', 'presets', 'quality_tiers', 'signin', 'storyboards', 'subtitle_size', 'subtitle_text',
             'udf',
             'user_shaders', 'view_math', 'vulkan_loader', 'win_com', 'win_jumplist', 'win_window', 'ytdlp_options'},
    # Both players (Qt and mpv), with the browser player's side of the native messaging, config,
    # the updates, diagnostics and the test pack.
    'player': {'__main__', 'about', 'app', 'app_identity', 'attached_overlay', 'audio_menu', 'backend', 'brand',
               'browser_bridge',
               'browser_protocol', 'component_updates', 'config', 'deno_runtime', 'diagnostics',
               'crop_check', 'display_integration', 'extension_setup', 'field_check', 'file_copy', 'file_copy_job', 'file_tracks', 'gpu_prepare', 'icons', 'local_addresses', 'local_app',
               'local_audio', 'local_audio_extras', 'local_disc', 'local_features', 'local_film', 'local_hdr',
               'local_control', 'local_copy', 'local_instance', 'local_keys', 'local_media', 'local_open', 'local_pipes', 'local_previews', 'local_queue', 'local_refresh',
               'local_release', 'local_replaygain', 'local_tour', 'matrix_check',
               'home_tour', 'local_shell', 'local_speed', 'local_ui', 'local_view', 'local_volume', 'local_ytdlp',
               'mpv_updates', 'offscreen', 'package_check', 'pipeline_editor', 'playback_log', 'player_log', 'player_ui',
               'prepare_screen', 'preset_player', 'preview_popup', 'previews', 'release_check', 'rescale_pipeline',
               'settings_check', 'shader_warmup', 'step_slider', 'subtitles', 'test_pack', 'user_shader_check', 'user_shader_editor',
               'user_shader_player', 'win_smtc', 'window_previews', 'youtube_audio', 'ytdlp',
               # PlayerWindow's parts, the mixins app.py builds it from
               'player_controls', 'player_display', 'player_events', 'player_failures', 'player_fit', 'player_info',
               'player_next', 'page_playlist',
               'player_motion', 'player_passes', 'player_picture', 'player_prepare', 'player_rate', 'player_shaders',
               'player_source', 'player_stages', 'player_subtitles'},
    # The extension's Python side: its native host and the WGSL made from the shaders.
    'browser': {'browser_shaders', 'caption_style', 'native_host', 'web_deband', 'web_denoise', 'web_double', 'web_glsl',
                'web_restore', 'web_sharpen', 'web_rescale'},
    # The AI tools for the local player: an MCP server over its control channel (the extra "mcp").
    'tools': {'local_mcp'},
    # Deband for ReShade.
    'games': {'game_deband', 'scripts/build_reshade_addon.py'},
    # The build, the installer and the launchers.
    'installer': {'installer/', 'scripts/app_icon.py', 'scripts/archive_runtime.py', 'scripts/bootstrap.py',
                  'scripts/build_firefox_extension.py', 'scripts/build_installer.py', 'scripts/build_native_host.py',
                  'scripts/build_release.py', 'scripts/build_shader_pack.py', 'scripts/check_installer.py',
                  'scripts/exe_resources.py', 'scripts/extension_licences.py', 'scripts/extension_package.py',
                  'scripts/firefox_copy.py', 'scripts/frozen_entry.py',
                  'scripts/microsoft_runtime_terms.py', 'scripts/mpv_update.py', 'scripts/qt_third_party.py',
                  'scripts/register_browser.py', 'scripts/run_from_source.py'},
}
# What each layer may import besides itself.
ALLOWED = {
    'shaders': set(),
    'core': {'shaders'},
    'player': {'core', 'shaders'},
    'browser': {'player', 'core', 'shaders'},
    'tools': {'player', 'core', 'shaders'},
    'games': {'shaders'},
    'installer': {'browser', 'games', 'player', 'core', 'shaders'},
}
QT = {'PySide6', 'shiboken6', 'qtawesome'}
TORCH = {'torch', 'torchvision', 'torchaudio'}
# Outside packages a layer must not import (named here for a clear message; OUTSIDE below allows
# none of them either). mpv: python-mpv, and subprocess and multiprocessing, which start it (the
# shader layer starts no process at all); nor does it call native code (ctypes).
FORBIDDEN = {
    'shaders': QT | TORCH | {'mpv', 'python_mpv', 'subprocess', 'multiprocessing', 'ctypes', '_ctypes', 'cffi',
                             '_winapi', '_posixsubprocess', 'pty', 'runpy', 'webbrowser'},
    'core': QT | TORCH,
}
# Routes to a process or to native code that are not imports, also kept out of the shader layer (process_routes):
# os's process functions and DLL search paths, and the process pool of concurrent.futures.
OS_PROCESS = {'system', 'startfile', 'popen', 'fork', 'forkpty', 'posix_spawn', 'posix_spawnp', 'add_dll_directory',
              *(f'exec{s}' for s in ('l', 'le', 'lp', 'lpe', 'v', 've', 'vp', 'vpe')),
              *(f'spawn{s}' for s in ('l', 'le', 'lp', 'lpe', 'v', 've', 'vp', 'vpe'))}
POOLS = {'ProcessPoolExecutor', 'InterpreterPoolExecutor'}
# asyncio's process functions (asyncio.create_subprocess_exec, an event loop's subprocess_exec) and its module
ASYNC_PROCESS = {'create_subprocess_exec', 'create_subprocess_shell', 'subprocess_exec', 'subprocess_shell'}
# Calls that load code by path, from a string or by a computed name: each counts as an import by a computed name
LOADERS = {'spec_from_file_location', 'spec_from_loader', 'module_from_spec', 'exec_module', 'load_module',
           'SourceFileLoader', 'SourcelessFileLoader', 'ExtensionFileLoader', 'zipimporter', 'run_path',
           'resolve_name', 'get_loader', 'find_loader'}
# Builtins that run a string as code (exec('import torch'))
RUNNERS = {'exec', 'eval'}
# Names under which an importer can be fetched: getattr(importlib, 'import_module') is an indirect use
IMPORTERS = {'import_module', '__import__', 'run_module', 'run_path'}
# The outside (not standard library) packages each layer may import: any other fails.
OUTSIDE = {
    'shaders': set(),
    'core': {'Cryptodome'},
    'player': QT | {'Cryptodome'},
    'browser': QT,
    'tools': QT | {'mcp', 'anyio'},
    'games': set(),
    'installer': QT | {'Cryptodome', 'PyInstaller', 'websockets'},  # offline Firefox signature check
}
PRODUCT_TORCH = TORCH       # the product imports no torch anywhere (it ships none)

# Import cycles between units of the shader and core layers, not removed yet.
ALLOWED_CYCLES = {
    # Restore's matrix-core passes (rca.mma, in functions) are written by Double's matrix-core
    # emitter (doubler.glsl), whose module-level variant state Double's planner, the tests and the
    # scripts outside the product set; Double builds on Restore's GLSL (doubler -> rca at the top). Moving
    # that emitter below both changes two plugins' shader generators.
    frozenset({'rca', 'doubler'}),
}
# Imports by a computed name: the module-level dict whose strings name the modules imported, and why.
DYNAMIC = {
    'luxacris.plugin_shaders': ('REGISTRY', "each plugin's generator, by REGISTRY's module names"),
    'luxacris.browser_shaders': ('WGSL_MODULES', "each plugin's WGSL module, by WGSL_MODULES' names"),
}


def luxacris_modules():
    """{'luxacris.rca.shader': path} for every module of the package."""
    out = {}
    for path in sorted(PACKAGE.rglob('*.py')):
        parts = list(path.relative_to(ROOT).with_suffix('').parts)
        if parts[-1] == '__init__':
            parts = parts[:-1]
        out['.'.join(parts)] = path
    return out


MODULES = luxacris_modules()
SCRIPTS = ROOT / 'scripts'
SCRIPT_NAMES = {p.stem if p.suffix == '.py' else p.name: p for p in SCRIPTS.iterdir()
                if (p.suffix == '.py' or p.is_dir()) and p.name != '__pycache__'}
TEST_NAMES = {p.stem for p in (ROOT / 'tests').glob('*.py')}


def rel(path):
    return path.relative_to(ROOT).as_posix()


def script(name):
    """'scripts/<name>.py' or 'scripts/<name>/' (a folder of scripts)."""
    path = SCRIPT_NAMES.get(name)
    return f'scripts/{name}' if path is None else rel(path) + ('/' if path.is_dir() else '')


def product_files():
    """{node: path}: luxacris's modules by dotted name, the product scripts and the installer by path."""
    out = dict(MODULES)
    listed = {entry for units in LAYERS.values() for entry in units if '/' in entry}
    for entry in listed:
        if entry.endswith('/'):
            for path in sorted((ROOT / entry).rglob('*.py')):
                out[rel(path)] = path
        else:
            out[entry] = ROOT / entry
    return out


def unit(node):
    """luxacris.rca.shader -> 'rca'; luxacris -> '__init__'; a file's path -> its listed entry."""
    if node == 'luxacris':
        return '__init__'
    if node.startswith('luxacris.'):
        return node.split('.')[1]
    for units in LAYERS.values():
        for entry in units:
            if '/' in entry and (node == entry or (entry.endswith('/') and node.startswith(entry))):
                return entry
    return None


def layer(node):
    name = unit(node)
    for layer_name, units in LAYERS.items():
        if name in units:
            return layer_name
    return None


def _luxacris_target(name, imported=()):
    """The luxacris module an import names: 'from luxacris.rca import shader' is luxacris.rca.shader."""
    found = []
    for item in imported or (None,):
        candidate = f'{name}.{item}' if item else name
        while candidate and candidate not in MODULES:
            candidate = candidate.rpartition('.')[0]
        found.append(candidate or name)
    return found


def _dynamic_names(tree, dict_name):
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == dict_name for t in node.targets):
            return sorted({c.value for c in ast.walk(node.value)
                           if isinstance(c, ast.Constant) and isinstance(c.value, str)
                           and f'luxacris.{c.value}' in MODULES})
    return []


def imports(node, path):
    """[(target, line, in_function)]: target a luxacris module, 'scripts/<name>' (a script or a
    folder of scripts/), 'tests/<name>', or the top-level name of an outside package."""
    tree = ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
    is_init = path.name == '__init__.py'
    base = node.split('.') if is_init else node.split('.')[:-1]
    out = []

    def named(name, line, fn, imported=()):
        top = name.split('.')[0]
        if top == 'luxacris':
            out.extend((t, line, fn) for t in _luxacris_target(name, imported))
        elif top == 'scripts':
            parts = name.split('.')
            if len(parts) > 1:
                out.append((script(parts[1]), line, fn))
            else:
                out.extend((script(item), line, fn) for item in imported)
        elif top == 'tests':
            out.append(('tests/', line, fn))
        elif top in SCRIPT_NAMES and top not in sys.stdlib_module_names:
            out.append((script(top), line, fn))      # a script (a product script's sibling), by its bare name
        elif top in TEST_NAMES and top not in sys.stdlib_module_names:
            out.append((f'tests/{top}', line, fn))
        else:
            out.append((top, line, fn))

    def visit(parent, fn):
        for child in ast.iter_child_nodes(parent):
            inner = fn or isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda))
            if isinstance(child, ast.Import):
                for alias in child.names:
                    named(alias.name, child.lineno, inner)
            elif isinstance(child, ast.ImportFrom):
                if child.level:
                    stem = base[:len(base) - (child.level - 1)]
                    name = '.'.join(stem + ([child.module] if child.module else []))
                else:
                    name = child.module or ''
                named(name, child.lineno, inner, [a.name for a in child.names])
            elif isinstance(child, ast.Call) and importer(child.func):
                called.add(id(child.func))
                call(child, inner)
            elif isinstance(child, ast.Call) and (callee(child.func) in LOADERS or runner(child.func)):
                called.add(id(child.func))
                out.append(('<computed>', child.lineno, inner))      # code by path, from a string, by a loader
            elif (isinstance(child, ast.Call) and isinstance(child.func, ast.Name) and child.func.id == 'getattr'
                  and len(child.args) > 1 and isinstance(child.args[1], ast.Constant)
                  and child.args[1].value in IMPORTERS | RUNNERS):
                out.append(('<indirect>', child.lineno, inner))      # getattr(importlib, 'import_module')
            elif (isinstance(child, (ast.Name, ast.Attribute)) and (importer(child) or runner(child))
                  and id(child) not in called):
                out.append(('<indirect>', child.lineno, inner))      # passed around: run = exec
            visit(child, inner)

    # import_module under another name: from importlib import import_module as load
    # and runpy's run_module (it imports and runs the module it names): from runpy import run_module
    aliases = {a.asname or a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names
               if (n.module, a.name) in (('importlib', 'import_module'), ('runpy', 'run_module'))}
    called = set()

    def importer(func):
        if isinstance(func, ast.Attribute):
            return func.attr in ('import_module', '__import__', 'run_module')
        return isinstance(func, ast.Name) and (func.id == '__import__' or func.id in aliases)

    # builtins under another name (import builtins as b, b2 = builtins) and exec or eval imported from it (from
    # builtins import exec as run)
    builtin_modules = {'builtins', '__builtins__'} | {
        a.asname for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names
        if a.name == 'builtins' and a.asname}
    while more := {t.id for n in ast.walk(tree) if isinstance(n, ast.Assign) and isinstance(n.value, ast.Name)
                   and n.value.id in builtin_modules for t in n.targets if isinstance(t, ast.Name)} - builtin_modules:
        builtin_modules |= more
    runners = RUNNERS | {a.asname or a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)
                         and n.module == 'builtins' for a in n.names if a.name in RUNNERS}

    def runner(func):
        """exec or eval, the builtin by its name or through builtins (not a method such as QApplication.exec)."""
        if isinstance(func, ast.Attribute):
            return func.attr in RUNNERS and isinstance(func.value, ast.Name) and func.value.id in builtin_modules
        return isinstance(func, ast.Name) and func.id in runners

    def callee(func):
        return func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else None

    def constants(node):
        if isinstance(node, (ast.List, ast.Tuple)) and all(
                isinstance(e, ast.Constant) and isinstance(e.value, str) for e in node.elts):
            return [e.value for e in node.elts]
        return None

    def call(node, fn):
        is_dunder = (node.func.attr if isinstance(node.func, ast.Attribute) else node.func.id) == '__import__'
        keywords = {k.arg: k.value for k in node.keywords}
        arg = node.args[0] if node.args else keywords.get('name', keywords.get('mod_name'))
        if not (isinstance(arg, ast.Constant) and isinstance(arg.value, str)) or arg.value.startswith('.'):
            out.append(('<computed>', node.lineno, fn))
            return
        fromlist = ()
        if is_dunder:
            level = node.args[4] if len(node.args) > 4 else keywords.get('level')
            if level is not None and not (isinstance(level, ast.Constant) and level.value == 0):
                out.append(('<computed>', node.lineno, fn))    # a relative __import__
                return
            listed = node.args[3] if len(node.args) > 3 else keywords.get('fromlist')
            fromlist = constants(listed) if listed is not None else ()
            if fromlist is None:
                out.append(('<computed>', node.lineno, fn))
                return
        named(arg.value, node.lineno, fn, list(fromlist))

    visit(tree, False)
    if node in DYNAMIC:
        line = next((line for target, line, _ in out if target == '<computed>'), 0)
        out.extend((f'luxacris.{name}', line, True) for name in _dynamic_names(tree, DYNAMIC[node][0]))
    return out


def process_routes(path):
    """[(what, line)]: the uses of os's process functions (os.system, from os import startfile, getattr(os,
    'popen'), an alias of os too), of concurrent.futures' process pool and of asyncio's process functions in a
    file."""
    tree = ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
    os_names = {a.asname or a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names
                if a.name == 'os'}
    out = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id in os_names \
                and n.attr in OS_PROCESS:
            out.append((f'os.{n.attr}', n.lineno))
        elif isinstance(n, ast.ImportFrom) and n.module == 'os':
            out += [(f'os.{a.name}', n.lineno) for a in n.names if a.name in OS_PROCESS or a.name == '*']
        elif isinstance(n, ast.ImportFrom) and (n.module or '').startswith('concurrent.futures'):
            out += [(f'{n.module}.{a.name}', n.lineno) for a in n.names
                    if a.name in POOLS or a.name == 'process' or n.module == 'concurrent.futures.process']
        elif isinstance(n, ast.ImportFrom) and (n.module or '').startswith('asyncio'):
            out += [(f'{n.module}.{a.name}', n.lineno) for a in n.names
                    if a.name in ASYNC_PROCESS or a.name == 'subprocess' or n.module == 'asyncio.subprocess']
        elif isinstance(n, ast.Import):
            out += [(a.name, n.lineno) for a in n.names
                    if a.name.startswith(('concurrent.futures.process', 'asyncio.subprocess'))]
        elif isinstance(n, ast.Attribute) and n.attr in POOLS | ASYNC_PROCESS:
            out.append((n.attr, n.lineno))
        elif (isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == 'getattr' and n.args
              and isinstance(n.args[0], ast.Name) and n.args[0].id in os_names):
            name = n.args[1].value if len(n.args) > 1 and isinstance(n.args[1], ast.Constant) else '<computed>'
            if name in OS_PROCESS or name == '<computed>':
                out.append((f'os.{name}', n.lineno))
    return out


FILES = product_files()
GRAPH = {node: imports(node, path) for node, path in FILES.items()}


def where(node, line, fn):
    return f'{rel(FILES[node])}:{line}{" (in a function)" if fn else ""}'


def test_every_product_module_is_in_one_layer():
    units = [u for units in LAYERS.values() for u in units]
    assert len(units) == len(set(units)), 'a unit is listed in two layers'
    missing = sorted({unit(node) or node for node in FILES if layer(node) is None})
    assert not missing, f'not in a layer (add each to LAYERS in tests/test_layers.py): {missing}'
    listed = {u for units in LAYERS.values() for u in units if '/' not in u}
    present = {unit(node) for node in MODULES}
    assert listed <= present, f'listed but gone: {sorted(listed - present)}'
    files = {u for units in LAYERS.values() for u in units if '/' in u}
    assert all((ROOT / f).exists() for f in files), [f for f in files if not (ROOT / f).exists()]


def test_no_import_goes_up_or_sideways():
    wrong = []
    for node, found in GRAPH.items():
        mine = layer(node)
        for target, line, fn in found:
            if target not in FILES:
                continue
            theirs = layer(target)
            if mine and theirs != mine and theirs not in ALLOWED[mine]:
                wrong.append(f'{where(node, line, fn)}: {mine} imports {target} ({theirs})')
    assert not wrong, '\n'.join(wrong)


def test_the_shader_layer_has_no_qt_mpv_or_torch_and_core_no_qt():
    wrong = []
    for node, found in GRAPH.items():
        banned = FORBIDDEN.get(layer(node), set())
        wrong += [f'{where(node, line, fn)}: {layer(node)} imports {target}'
                  for target, line, fn in found if target in banned]
    assert not wrong, '\n'.join(wrong)


def test_the_shader_layer_starts_no_process_by_other_routes():
    """os.system, os.startfile, os.popen, the exec and spawn families, fork, DLL search paths and the process
    pool: none in the shader layer (subprocess, multiprocessing and the native modules are FORBIDDEN imports)."""
    wrong = [f'{rel(FILES[node])}:{line}: {what}' for node in FILES if layer(node) == 'shaders'
             for what, line in process_routes(FILES[node])]
    assert not wrong, '\n'.join(wrong)


def test_each_layer_imports_only_its_listed_outside_packages():
    wrong = []
    for node, found in GRAPH.items():
        allowed = OUTSIDE.get(layer(node), set())
        for target, line, fn in found:
            if (target in FILES or target.startswith(('luxacris', 'scripts/', 'tests/', '<'))
                    or target in sys.stdlib_module_names or target in allowed):
                continue
            wrong.append(f'{where(node, line, fn)}: {layer(node)} imports {target} (not in OUTSIDE)')
    assert not wrong, '\n'.join(wrong)


def _literal(path, name):
    tree = ast.parse(path.read_text(encoding='utf-8'))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            return ast.literal_eval(node.value)
    raise AssertionError(f'{rel(path)} has no {name}')


def test_the_plugins_and_the_shader_licence_are_in_the_shader_layer_and_the_wgsl_in_the_browser():
    """The anchors: every generator REGISTRY names and every Apache-2.0 module but the browser's
    (tests/test_licence.py APACHE_PATHS; matrix_cores, which probes the GPU, is core and GPL) are
    shaders; the WGSL modules are the browser's."""
    registry = _dynamic_names(ast.parse(FILES['luxacris.plugin_shaders'].read_text(encoding='utf-8')), 'REGISTRY')
    assert len(registry) >= 10 and all(layer(f'luxacris.{m}') == 'shaders' for m in registry), registry
    apache = [p for p in _literal(ROOT / 'tests' / 'test_licence.py', 'APACHE_PATHS')
              if p.startswith('luxacris/') and not p.startswith('luxacris/web_') and p != 'luxacris/__init__.py']
    modules = [p.rstrip('/').removesuffix('.py').replace('/', '.') for p in apache]
    modules = [m for m in modules if m in MODULES]          # luxacris/shaders/ is data
    assert len(modules) == len(apache) - 1 and all(layer(m) == 'shaders' for m in modules), modules
    assert layer('luxacris.matrix_cores') == 'core'
    wgsl = _literal(FILES['luxacris.browser_shaders'], 'WGSL_MODULES')
    assert wgsl and all(layer(f'luxacris.{m}') == 'browser' for m in wgsl.values()), wgsl


def test_the_product_imports_no_non_product_code():
    wrong = []
    for node, found in GRAPH.items():
        for target, line, fn in found:
            outside = target.startswith('tests/') or target in PRODUCT_TORCH or (
                target.startswith('scripts/') and layer(target) is None)
            if outside:
                wrong.append(f'{where(node, line, fn)}: imports {target}')
    assert not wrong, '\n'.join(wrong)


def test_imports_by_a_computed_name_are_listed():
    indirect = [where(node, line, fn) for node, found in GRAPH.items() for target, line, fn in found
                if target == '<indirect>']
    assert not indirect, f'import_module / __import__ used other than by a direct call: {indirect}'
    computed = sorted({node for node, found in GRAPH.items() for target, _, _ in found if target == '<computed>'})
    assert computed == sorted(DYNAMIC), f'imports by a computed name (add each to DYNAMIC): {computed}'
    for node, (dict_name, _) in DYNAMIC.items():
        assert _dynamic_names(ast.parse(FILES[node].read_text(encoding='utf-8')), dict_name), node


def cycles(layers=('shaders', 'core')):
    """The strongly connected sets of units (more than one) among the given layers' units."""
    edges = {}
    for node, found in GRAPH.items():
        if layer(node) not in layers:
            continue
        for target, _, _ in found:
            if target in MODULES and layer(target) in layers and unit(target) != unit(node):
                edges.setdefault(unit(node), set()).add(unit(target))
    index, low, stack, on, out = {}, {}, [], set(), []

    def connect(v):
        index[v] = low[v] = len(index)
        stack.append(v)
        on.add(v)
        for w in sorted(edges.get(v, ())):
            if w not in index:
                connect(w)
                low[v] = min(low[v], low[w])
            elif w in on:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            group = set()
            while True:
                w = stack.pop()
                on.discard(w)
                group.add(w)
                if w == v:
                    break
            if len(group) > 1:
                out.append(frozenset(group))

    for v in sorted(edges):
        if v not in index:
            connect(v)
    return out


def test_no_import_cycle_in_the_shader_and_core_layers():
    found = set(cycles())
    assert found <= ALLOWED_CYCLES, f'import cycles: {sorted(map(sorted, found - ALLOWED_CYCLES))}'
    assert ALLOWED_CYCLES <= found, f'gone, remove from ALLOWED_CYCLES: {sorted(map(sorted, ALLOWED_CYCLES - found))}'


def test_the_reader_sees_in_function_relative_and_computed_imports(tmp_path):
    """The parser itself: an in-function relative import, a from-import of a submodule, a
    constant import_module and a computed one."""
    path = tmp_path / 'probe.py'
    path.write_text('from . import rca\nfrom .rca import shader\nimport importlib\n'
                    'from importlib import import_module as load\nfrom typing import TYPE_CHECKING\n'
                    'if TYPE_CHECKING:\n    from . import backend\n'
                    'def f(name):\n    from ..luxacris import app\n    importlib.import_module("PySide6.QtCore")\n'
                    '    load("torch")\n    __import__("luxacris", fromlist=["config"])\n'
                    '    __import__("luxacris.rca", None, None, ["glsl"])\n    later = importlib.import_module\n'
                    '    return importlib.import_module(f"luxacris.{name}")\n', encoding='utf-8')
    found = {(t, fn) for t, _, fn in imports('luxacris.probe', path)}
    assert {('luxacris.rca', False), ('luxacris.rca.shader', False), ('luxacris.app', True), ('PySide6', True),
            ('luxacris.backend', False), ('torch', True), ('luxacris.config', True), ('luxacris.rca.glsl', True),
            ('<indirect>', True), ('<computed>', True), ('importlib', False)} <= found


@pytest.mark.parametrize('source, target', [
    ('import runpy\nrunpy.run_module("luxacris.app")\n', 'luxacris.app'),
    ('from runpy import run_module as run\nrun("torch")\n', 'torch'),
    ('import runpy\nrunpy.run_path("x.py")\n', '<computed>'),
    ('import importlib.util\ns = importlib.util.spec_from_file_location("m", "m.py")\n', '<computed>'),
    ('def f(spec, m):\n    spec.loader.exec_module(m)\n', '<computed>'),
    ('import pkgutil\npkgutil.resolve_name("torch:nn")\n', '<computed>'),
    ('exec("import torch")\n', '<computed>'),
    ('eval("__import__(\'torch\')")\n', '<computed>'),
    ('import importlib\ngetattr(importlib, "import_module")("torch")\n', '<indirect>'),
    ('import builtins\nbuiltins.exec("import torch")\n', '<computed>'),
    ('import builtins\ngetattr(builtins, "exec")("import torch")\n', '<indirect>'),
    ('run = exec\nrun("import torch")\n', '<indirect>'),
    ('import builtins\nrun = builtins.eval\n', '<indirect>'),
    ('from builtins import exec as e\ne("import torch")\n', '<computed>'),
    ('import builtins as b\nb.exec("import torch")\n', '<computed>'),
    ('import builtins as b\nrun = b.eval\n', '<indirect>'),
    ('import builtins\nb2 = builtins\nb3 = b2\nb3.exec("import torch")\n', '<computed>'),
])
def test_the_reader_sees_loaders_runpy_and_code_from_strings(tmp_path, source, target):
    path = tmp_path / 'probe.py'
    path.write_text(source, encoding='utf-8')
    assert target in {t for t, _, _ in imports('luxacris.probe', path)}


@pytest.mark.parametrize('source, what', [
    ('import os\nos.system("x")\n', 'os.system'),
    ('import os as o\no.startfile("x")\n', 'os.startfile'),
    ('from os import popen\n', 'os.popen'),
    ('import os\nos.execv("x", [])\n', 'os.execv'),
    ('import os\nos.spawnl(0, "x")\n', 'os.spawnl'),
    ('import os\nos.add_dll_directory("x")\n', 'os.add_dll_directory'),
    ('import os\ngetattr(os, "system")("x")\n', 'os.system'),
    ('from concurrent.futures import ProcessPoolExecutor\n', 'concurrent.futures.ProcessPoolExecutor'),
    ('import concurrent.futures\nconcurrent.futures.ProcessPoolExecutor()\n', 'ProcessPoolExecutor'),
    ('import concurrent.futures.process\n', 'concurrent.futures.process'),
    ('import asyncio\nasyncio.create_subprocess_exec("x")\n', 'create_subprocess_exec'),
    ('from asyncio import create_subprocess_shell\n', 'asyncio.create_subprocess_shell'),
    ('import asyncio.subprocess\n', 'asyncio.subprocess'),
    ('def f(loop):\n    loop.subprocess_exec(None, "x")\n', 'subprocess_exec'),
])
def test_the_process_routes_reader(tmp_path, source, what):
    path = tmp_path / 'probe.py'
    path.write_text(source, encoding='utf-8')
    assert what in {w for w, _ in process_routes(path)}
    path.write_text('import os\nos.path.join("a", "b")\nfrom concurrent.futures import ThreadPoolExecutor\n',
                    encoding='utf-8')
    assert process_routes(path) == []
