# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""A test that rebinds a name of luxacris.app must reach every code that reads it. Since the split
(PlayerWindow's parts in player_*.py), a name app.py only re-exports, or no longer has, would be
patched there to no effect; and a name app.py reads that one of its parts also imports into its
own globals would be patched for app.py alone. Patch each module that reads it
(player_shaders.SHADER_CACHE), or an attribute of the object they share: a patch of an attribute
of something app holds (app.time.monotonic, 'luxacris.app.display_mode.window_device') reaches
every user, and is allowed."""
import ast
import dis
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / 'luxacris' / 'app.py'
NOT_PARTS = {'player_ui', 'player_log'}     # player_*.py modules that are not PlayerWindow's parts
APP_NAME = 'luxacris.app'
# Expressions that are the app module whatever a file imports (ast.unparse's spelling).
ALWAYS = {APP_NAME, f"sys.modules['{APP_NAME}']"}


def global_reads(path, with_module_level=True):
    """The module globals a file's code reads (LOAD_GLOBAL; LOAD_NAME in class bodies, and at the
    top level if with_module_level)."""
    names = set()

    def walk(code, module_level):
        for ins in dis.get_instructions(code):
            if ins.opname == 'LOAD_GLOBAL' or (ins.opname == 'LOAD_NAME' and (with_module_level or not module_level)):
                names.add(ins.argval)
        for const in code.co_consts:
            if isinstance(const, types.CodeType):
                walk(const, False)

    walk(compile(path.read_text(encoding='utf-8'), str(path), 'exec'), True)
    return names


def top_bindings(path):
    """The names a module binds at its top level (imports, definitions, assignments)."""
    names = set()
    for node in ast.parse(path.read_text(encoding='utf-8')).body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names |= {(a.asname or a.name).split('.')[0] for a in node.names}
        elif isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                names |= {n.id for n in ast.walk(target) if isinstance(n, ast.Name)}
    return names


def app_reads():
    """What app.py's functions and classes read from its globals, and the functions and classes it
    defines (main, PlayerWindow: its importers read app's binding, `from luxacris.app import main` at
    call time, as the launchers do)."""
    source = APP.read_text(encoding='utf-8')
    return global_reads(APP, with_module_level=False) | {
        node.name for node in ast.parse(source).body if isinstance(node, (ast.FunctionDef, ast.ClassDef))}


def part_reads():
    """{name: [part]}: the names each of PlayerWindow's parts reads from its own globals."""
    readers = {}
    for path in sorted((ROOT / 'luxacris').glob('player_*.py')):
        if path.stem in NOT_PARTS:
            continue
        for name in global_reads(path) & top_bindings(path):
            readers.setdefault(name, []).append(path.stem)
    return readers


def app_aliases(tree):
    """The expressions a test file names the luxacris.app module by."""
    aliases = set(ALWAYS)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == 'luxacris':
            aliases |= {a.asname or a.name for a in node.names if a.name == 'app'}
        elif isinstance(node, ast.Import):
            aliases |= {a.asname for a in node.names if a.name == APP_NAME and a.asname}
        elif (isinstance(node, ast.Assign) and isinstance(node.value, ast.Call) and node.value.args
              and _name(node.value.func) in ('import_module', '__import__')
              and _string(node.value.args[0]) == APP_NAME):
            aliases |= {t.id for t in node.targets if isinstance(t, ast.Name)}
    return aliases


def _name(func):
    return func.attr if isinstance(func, ast.Attribute) else getattr(func, 'id', None)


def _string(node):
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _arg(call, index, keyword):
    if len(call.args) > index:
        return call.args[index]
    return next((k.value for k in call.keywords if k.arg == keyword), None)


def _namespace(node, aliases):
    """True when node is app's namespace dict: vars(app) or app.__dict__."""
    if isinstance(node, ast.Call) and _name(node.func) == 'vars' and node.args:
        return ast.unparse(node.args[0]) in aliases
    return isinstance(node, ast.Attribute) and node.attr == '__dict__' and ast.unparse(node.value) in aliases


def patched_names(tree, aliases):
    """[(line, name)]: each name of luxacris.app the file rebinds."""
    found = []
    prefix = APP_NAME + '.'
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            kind = _name(node.func)
            target = _arg(node, 0, 'target')
            if target is None:
                continue
            text = _string(target)
            if kind in ('setattr', 'delattr', 'patch', 'object'):
                if text is not None:
                    if text.startswith(prefix) and '.' not in text[len(prefix):]:
                        found.append((node.lineno, text[len(prefix):]))   # longer: an attribute of X
                elif ast.unparse(target) in aliases and kind != 'patch':
                    name = _string(_arg(node, 1, 'attribute' if kind == 'object' else 'name') or ast.Constant(None))
                    if name is not None:
                        found.append((node.lineno, name))
            elif kind == 'multiple' and (text == APP_NAME or ast.unparse(target) in aliases):
                found += [(node.lineno, k.arg) for k in node.keywords if k.arg]
            elif kind in ('setitem', 'delitem') and _namespace(target, aliases):
                name = _string(_arg(node, 1, 'name') or ast.Constant(None))
                if name is not None:
                    found.append((node.lineno, name))
            elif kind == 'dict' and _namespace(target, aliases) and len(node.args) > 1:
                values = node.args[1]
                if isinstance(values, ast.Dict):
                    found += [(node.lineno, _string(k)) for k in values.keys if k is not None and _string(k)]
        elif isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign, ast.Delete)):
            targets = node.targets if isinstance(node, (ast.Assign, ast.Delete)) else [node.target]
            for target in targets:
                if isinstance(target, ast.Attribute) and ast.unparse(target.value) in aliases:
                    found.append((node.lineno, target.attr))
                elif isinstance(target, ast.Subscript) and _namespace(target.value, aliases) and _string(target.slice):
                    found.append((node.lineno, _string(target.slice)))
    return found


def problems(tree, reads, readers):
    """What is wrong with each patch of app in a parsed file."""
    out = []
    for line, name in patched_names(tree, app_aliases(tree)):
        if name not in reads:
            out.append((line, name, 'app.py does not read it: patch the module that uses it'))
        elif name in readers:
            out.append((line, name, f'{", ".join(readers[name])} also read it from their own globals: patch each '
                                    'module that reads it, or an attribute of the object'))
    return out


def test_tests_patch_only_what_app_alone_reads():
    reads, readers = app_reads(), part_reads()
    bad = []
    for path in sorted((ROOT / 'tests').glob('*.py')):
        text = path.read_text(encoding='utf-8')
        if 'luxacris' not in text or 'app' not in text:
            continue
        bad += [f'{path.name}:{line} {name}: {why}' for line, name, why in problems(ast.parse(text), reads, readers)]
    assert not bad, bad


SELF_CHECK = {      # each form of patching app's SHADER_CACHE, which app.py does not read
    'monkeypatch alias': "import luxacris.app as a\nmonkeypatch.setattr(a, 'SHADER_CACHE', 1)",
    'from-import alias': "from luxacris import app as appmod\nmonkeypatch.setattr(appmod, 'SHADER_CACHE', 1)",
    'from-import with others': "from luxacris import app, backend\nmonkeypatch.setattr(app, 'SHADER_CACHE', 1)",
    'parenthesised from-import': "from luxacris import (backend,\n    app as A2)\nA2.SHADER_CACHE = 1",
    'monkeypatch string': "monkeypatch.setattr('luxacris.app.SHADER_CACHE', 1)",
    'mock.patch string': "from unittest import mock\nwith mock.patch('luxacris.app.SHADER_CACHE', 1):\n    pass",
    'patch decorator': "from unittest.mock import patch\n@patch('luxacris.app.SHADER_CACHE', 1)\ndef test(): pass",
    'patch target keyword': "from unittest import mock\nmock.patch(target='luxacris.app.SHADER_CACHE', new=1)",
    'patch.object': "import luxacris.app as a\nfrom unittest import mock\nmock.patch.object(a, 'SHADER_CACHE', 1)",
    'patch.multiple': "import luxacris.app as a\nfrom unittest import mock\nmock.patch.multiple(a, SHADER_CACHE=1)",
    'patch.multiple string': "from unittest import mock\nmock.patch.multiple('luxacris.app', SHADER_CACHE=1)",
    'setattr keyword name': "import luxacris.app as a\nmonkeypatch.setattr(a, name='SHADER_CACHE', value=1)",
    'builtin setattr': "import luxacris.app as A\nsetattr(A, 'SHADER_CACHE', 1)",
    'import luxacris, then luxacris.app.X': 'import luxacris\nluxacris.app.SHADER_CACHE = 1',
    'import luxacris.app, then setattr': "import luxacris.app\nmonkeypatch.setattr(luxacris.app, 'SHADER_CACHE', 1)",
    'sys.modules': "import sys\nsys.modules['luxacris.app'].SHADER_CACHE = 1",
    'importlib': "import importlib\nm = importlib.import_module('luxacris.app')\nm.SHADER_CACHE = 1",
    'setitem on vars': "import luxacris.app as a\nmonkeypatch.setitem(vars(a), 'SHADER_CACHE', 1)",
    'setitem on __dict__': "import luxacris.app as a\nmonkeypatch.setitem(a.__dict__, 'SHADER_CACHE', 1)",
    'vars item assignment': "import luxacris.app as a\nvars(a)['SHADER_CACHE'] = 1",
    'patch.dict on vars': "import luxacris.app as a\nfrom unittest import mock\nmock.patch.dict(vars(a), {'SHADER_CACHE': 1})",
}
ALLOWED = {         # an attribute of an object app holds: every reader sees it
    'attribute of a held module': "import luxacris.app as a\nmonkeypatch.setattr(a.time, 'monotonic', 1)",
    'string to an attribute': "monkeypatch.setattr('luxacris.app.time.monotonic', 1)",
    'patch of an attribute': "from unittest import mock\nmock.patch('luxacris.app.QTimer.singleShot', 1)",
    'app alone reads it': "import luxacris.app as a\nmonkeypatch.setattr(a, 'QApplication', 1)",
    'app defines it': "import luxacris.app as a\nmonkeypatch.setattr(a, 'main', 1)",
}


def test_the_check_sees_each_form_of_patch():
    reads, readers = app_reads(), part_reads()
    assert 'SHADER_CACHE' not in reads and 'QApplication' in reads and 'QApplication' not in readers
    for label, source in SELF_CHECK.items():
        assert [name for _, name, _ in problems(ast.parse(source), reads, readers)] == ['SHADER_CACHE'], label
    for label, source in ALLOWED.items():
        assert problems(ast.parse(source), reads, readers) == [], label


def test_the_check_sees_a_half_patch():
    """A name app.py reads that a part also holds in its own globals: the patch reaches app.py alone."""
    reads, readers = app_reads(), part_reads()
    assert {'QTimer', 'DEBANDERS', 'DENOISERS', 'rescale_policy'} <= set(readers) & reads
    for source in ("import luxacris.app as a\nmonkeypatch.setattr(a, 'QTimer', 1)",
                   "monkeypatch.setattr('luxacris.app.DENOISERS', 1)"):
        (_, _, why), = problems(ast.parse(source), reads, readers)
        assert 'patch each module that reads it, or an attribute of the object' in why
