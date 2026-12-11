# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""luxacris/atomic_file.py: a file written whole, and the guard that it stays the one routine for it.

The guard reads the product's and the scripts' Python with ast: a file replaced or renamed
(`os.replace`, `os.rename`, `shutil.move`, under any alias or imported by name; `Path.replace` /
`Path.rename`, bound with one argument or `target=`, or through the class) or a temporary file made
for it (`tempfile.mkstemp`, `NamedTemporaryFile`) is a hand-rolled write unless MOVES lists its
function with the reason it is not one."""
import ast
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

from luxacris import atomic_file

ROOT = Path(__file__).resolve().parents[1]
SCANNED = ('luxacris', 'scripts', 'installer')

# (file, function): why it moves a file itself. Each is a move of something made elsewhere, not a
# write of content in hand.
MOVES = {
    ('luxacris/atomic_file.py', '_write'): 'the routine itself',
    ('luxacris/local_library.py', '_set_aside'): 'a corrupt store set aside (library.json.bad)',
    ('luxacris/previews.py', '_event'): "mpv's screenshot, written by mpv to a temporary name",
    ('luxacris/file_copy_job.py', 'commit'): 'a processed copy, written by mpv and put together by ffmpeg '
                                             'under a temporary name',
    ('luxacris/user_shader_check.py', 'write'): 'a check clip, streamed by shader_warmup.write_clip to a '
                                                'temporary name (25 MB at 2160p)',
    ('luxacris/component_updates.py', '_check_for_update'): 'a downloaded, checked yt-dlp moved into its folder',
    ('luxacris/deno_runtime.py', '_download'): 'a downloaded deno moved into its folder once it has started',
    ('luxacris/mpv_updates.py', 'check_for_update'): 'an extracted, checked mpv build moved into its folder',
    ('scripts/bootstrap.py', 'move'): "an extracted, checked mpv build moved into the checkout's folder",
    ('scripts/archive_runtime.py', 'archive'): 'a copied file checked against its source before the move '
                                                '(a mismatch is left for inspection)',
    ('scripts/build_native_host.py', 'put_in_place'): 'the built launcher moved in; a running one set aside',
    ('scripts/build_firefox_extension.py', 'build'): 'the staged build folder renamed into place',
    ('scripts/build_installer.py', 'main'): "PyInstaller's executable renamed",
    ('scripts/build_release.py', 'clear_folder'): 'an earlier release folder set aside',
    ('scripts/check_installer.py', 'drop_backup'): 'a restored update-cache backup set aside before its deletion',
    ('scripts/check_installer.py', 'main'): 'an update-cache backup, copied beside it, renamed when whole',
    ('scripts/firefox_copy.py', 'own'): 'a copied Firefox folder renamed into place when whole; a copy without its '
                                        'policy, an older one or a half-made one set aside before its deletion',
    ('installer/mpv-patches/collect-sources.py', 'fetch'): "a download streamed to .part (run by MSYS2's "
                                                           'Python, outside the package)',
}
MOVES_IN = {('scripts/build_native_host.py', 'put_in_place'): 2,      # moves in a function, where not one
            ('scripts/firefox_copy.py', 'own'): 3}


# The module functions that move a file or make a temporary one, by module.
MOVERS = {'os': ('replace', 'rename', 'renames'), 'shutil': ('move',),
          'tempfile': ('mkstemp', 'NamedTemporaryFile')}
PATH_CLASSES = ('Path', 'WindowsPath', 'PosixPath', 'PurePath')


def _calls(tree):
    """[(function name, line, what)] of the moves and temporary files in a module's ast."""
    modules, bare = {}, {}       # alias -> module (import os as _os); name -> 'os.replace' (from os import ...)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                top = a.name.split('.')[0]          # import os.path binds os
                if a.asname is None and top in MOVERS:
                    modules[top] = top
                elif a.name in MOVERS:
                    modules[a.asname] = a.name
        elif isinstance(node, ast.ImportFrom) and node.module in MOVERS and not node.level:
            for a in node.names:
                if a.name in MOVERS[node.module]:
                    bare[a.asname or a.name] = f'{node.module}.{a.name}'
    found = []

    def visit(node, function):
        for child in ast.iter_child_nodes(node):
            name = child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else function
            if isinstance(child, ast.Call):
                what = _move(child, modules, bare)
                if what:
                    found.append((function, child.lineno, what))
            visit(child, name)
    visit(tree, '<module>')
    return found


def _move(call, modules, bare):
    func = call.func
    if isinstance(func, ast.Name):
        return bare.get(func.id)
    if not isinstance(func, ast.Attribute):
        return None
    owner = func.value.id if isinstance(func.value, ast.Name) else None
    if owner in modules:
        module = modules[owner]
        return f'{module}.{func.attr}' if func.attr in MOVERS[module] else None
    if func.attr not in ('replace', 'rename'):
        return None
    # Path.replace(path, target) unbound, through the class (pathlib.Path too).
    cls = func.value.attr if isinstance(func.value, ast.Attribute) else owner
    if cls in PATH_CLASSES:
        return f'Path.{func.attr}'
    # path.replace(target) / path.rename(target=...): one argument, positional or `target=`; str.replace
    # takes two, dataclasses.replace its fields by keyword.
    if owner == 'dataclasses':
        return None
    if len(call.args) + len(call.keywords) == 1 and (call.args or call.keywords[0].arg == 'target'):
        return f'.{func.attr}()'
    return None


def _sources():
    for top in SCANNED:
        for path in sorted((ROOT / top).rglob('*.py')):
            if '__pycache__' not in path.parts:
                yield path.relative_to(ROOT).as_posix(), path


def test_no_file_is_written_whole_by_hand():
    """A new write through a temporary file uses atomic_file (or MOVES says why it is a move)."""
    found, seen = [], {}
    for rel, path in _sources():
        for function, line, what in _calls(ast.parse(path.read_text(encoding='utf-8'), str(path))):
            if (rel, function) in MOVES:
                seen[rel, function] = seen.get((rel, function), 0) + 1
            else:
                found.append(f'{rel}:{line} {function}: {what}')
    assert not found, 'write the file with luxacris.atomic_file (or list the move in MOVES):\n' + '\n'.join(found)
    # Each listed function moves as many files as it did when it was listed: a copy added beside one fails too.
    assert seen == {key: MOVES_IN.get(key, 1) for key in MOVES}


def _seen(source):
    return [(f, w) for f, _, w in _calls(ast.parse(source))]


def test_the_guard_sees_a_hand_rolled_copy():
    assert _seen('import os, tempfile\n'
                 'def save(path, text):\n'
                 '    tmp = path.with_name(path.name + ".tmp")\n'
                 '    tmp.write_text(text)\n'
                 '    tmp.replace(path)\n'
                 'def other(a, b):\n'
                 '    os.replace(a, b)\n'
                 '    fd, name = tempfile.mkstemp()\n') == [('save', '.replace()'), ('other', 'os.replace'),
                                                            ('other', 'tempfile.mkstemp')]


@pytest.mark.parametrize('source, what', [
    ('import os as _os\ndef f(a, b):\n    _os.replace(a, b)\n', 'os.replace'),
    ('import os.path\ndef f(a, b):\n    os.replace(a, b)\n', 'os.replace'),
    ('from os import replace\ndef f(a, b):\n    replace(a, b)\n', 'os.replace'),
    ('from os import rename as mv\ndef f(a, b):\n    mv(a, b)\n', 'os.rename'),
    ('import shutil as sh\ndef f(a, b):\n    sh.move(a, b)\n', 'shutil.move'),
    ('from tempfile import NamedTemporaryFile\ndef f():\n    NamedTemporaryFile(delete=False)\n',
     'tempfile.NamedTemporaryFile'),
    ('from pathlib import Path\ndef f(a, b):\n    Path.replace(a, b)\n', 'Path.replace'),
    ('import pathlib\ndef f(a, b):\n    pathlib.Path.rename(a, b)\n', 'Path.rename'),
    ('def f(a, b):\n    a.rename(target=b)\n', '.rename()'),
    ('def f(a):\n    a.replace("state.json")\n', '.replace()'),          # a literal target is a move too
])
def test_the_guard_sees_each_form(source, what):
    assert _seen(source) == [('f', what)]


def test_the_guard_leaves_text_and_records_alone():
    assert _seen('import dataclasses\n'
                 'def f(a, text):\n'
                 '    return text.replace("a", "b"), dataclasses.replace(a, b=1), a.replace(b=1)\n') == []


# The helper.

def test_a_write_replaces_the_file_whole_and_leaves_nothing_beside_it(tmp_path):
    path = tmp_path / 'state.json'
    path.write_text('old', encoding='utf-8')
    atomic_file.write_text(path, 'new\n')
    assert path.read_bytes() == ('new' + os.linesep).encode()        # newline=None: the platform's line ends
    atomic_file.write_text(path, 'a\nb', newline='\n')
    assert path.read_bytes() == b'a\nb'
    atomic_file.write_bytes(path, b'\x00\xff')
    assert path.read_bytes() == b'\x00\xff'
    atomic_file.write_text(path, 'x', fsync=True)
    atomic_file.write_bytes(path, b'y', fsync=True)
    assert path.read_bytes() == b'y'
    assert [p.name for p in tmp_path.iterdir()] == ['state.json']


def test_encodings(tmp_path):
    path = tmp_path / 'marker.json'
    atomic_file.write_text(path, 'Café ✓')
    assert path.read_bytes() == 'Café ✓'.encode('utf-8')
    atomic_file.write_text(path, 'Café', encoding='cp1252')
    assert path.read_bytes() == b'Caf\xe9'
    with pytest.raises(UnicodeEncodeError):              # ascii only: the old file stays, whole
        atomic_file.write_text(path, 'Café', encoding='ascii')
    assert path.read_bytes() == b'Caf\xe9'
    assert [p.name for p in tmp_path.iterdir()] == ['marker.json']


@pytest.mark.parametrize('error', [OSError(28, 'No space left on device'), KeyboardInterrupt()])
def test_an_interrupted_write_leaves_the_old_file(tmp_path, monkeypatch, error):
    path = tmp_path / 'library.json'
    path.write_text('old', encoding='utf-8')
    real = Path.write_text

    def cut(self, text, *args, **kwargs):               # half the text is on the disk, then it stops
        real(self, text[:len(text) // 2], *args, **kwargs)
        raise error
    monkeypatch.setattr(Path, 'write_text', cut)
    with pytest.raises(type(error)):
        atomic_file.write_text(path, 'a new text, never whole')
    assert path.read_text(encoding='utf-8') == 'old'
    assert [p.name for p in tmp_path.iterdir()] == ['library.json']


@pytest.mark.parametrize('write', [lambda p: atomic_file.write_text(p, 'new', fsync=True),
                                   lambda p: atomic_file.write_bytes(p, b'new', fsync=True)])
def test_an_interrupted_synced_write_leaves_the_old_file(tmp_path, monkeypatch, write):
    path = tmp_path / 'library.json'
    path.write_text('old', encoding='utf-8')

    def cut(fd):                                        # the data is written, the sync fails
        raise OSError(5, 'Input/output error')
    monkeypatch.setattr(os, 'fsync', cut)
    with pytest.raises(OSError):
        write(path)
    assert path.read_text(encoding='utf-8') == 'old' and [p.name for p in tmp_path.iterdir()] == ['library.json']


def test_a_failed_replace_leaves_the_old_file(tmp_path, monkeypatch):
    path = tmp_path / 'cost.json'
    path.write_text('old', encoding='utf-8')

    def fail(src, dst):
        raise OSError('the disk went away')
    monkeypatch.setattr(os, 'replace', fail)
    with pytest.raises(OSError):
        atomic_file.write_text(path, 'new')
    assert path.read_text(encoding='utf-8') == 'old' and [p.name for p in tmp_path.iterdir()] == ['cost.json']


def test_a_killed_writer_leaves_the_old_file_and_only_its_temporary_file(tmp_path):
    """A process killed in the middle of the write: the file is the old one, whole."""
    path = tmp_path / 'state.json'
    path.write_text('old', encoding='utf-8')
    child = ('import os, sys\n'
             f'sys.path.insert(0, {str(ROOT)!r})\n'
             'from pathlib import Path\n'
             'from luxacris import atomic_file\n'
             'def killed(self, text, *args, **kwargs):\n'
             '    with open(self, "w", encoding="utf-8") as f:\n'
             '        f.write(text[:3]); f.flush()\n'
             '    os._exit(9)\n'
             'Path.write_text = killed\n'
             'atomic_file.write_text(Path(sys.argv[1]), "new and long")\n')
    done = subprocess.run([sys.executable, '-c', child, str(path)], timeout=60,
                          creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    assert done.returncode == 9
    assert path.read_text(encoding='utf-8') == 'old'
    [left] = [p for p in tmp_path.iterdir() if p != path]
    assert left.name.startswith('state.json.') and left.suffix == '.tmp'


def test_a_write_removes_its_files_temporary_files_left_by_killed_writes(tmp_path, monkeypatch):
    """A killed write's temporary file goes with the file's first write in a process, once older than
    STALE_S; a fresh one (another writer at work), another file's, a given temporary file's name and other
    names stay; the next writes of the same file do not read the folder again."""
    monkeypatch.setattr(atomic_file, '_SWEPT', set())
    path = tmp_path / 'library.json'
    old = time.time() - atomic_file.STALE_S - 60
    stale = tmp_path / 'library.json.4242-0123abcd.tmp'
    fresh = tmp_path / 'library.json.4243-89abcdef.tmp'
    other = tmp_path / 'library.json.bak.4242-0123abcd.tmp'
    given = tmp_path / 'library.json.tmp'
    near = tmp_path / 'library.jsonx.4242-0123abcd.tmp'
    for item in (stale, fresh, other, given, near):
        item.write_text('part', encoding='utf-8')
        if item is not fresh:
            os.utime(item, (old, old))
    atomic_file.write_text(path, 'new')
    assert path.read_text(encoding='utf-8') == 'new' and not stale.exists()
    assert fresh.exists() and other.exists() and given.exists() and near.exists()
    # once per file and process: a later leftover waits for the next process
    stale.write_text('part', encoding='utf-8')
    os.utime(stale, (old, old))
    atomic_file.write_text(path, 'newer')
    assert stale.exists()
    # a given temporary file's writer does not sweep (its own cleanup runs by that name)
    monkeypatch.setattr(atomic_file, '_SWEPT', set())
    atomic_file.write_text(path, 'newest', temp=tmp_path / 'mine.tmp')
    assert stale.exists()
    atomic_file.write_text(path, 'last')
    assert not stale.exists()


def test_a_name_with_glob_characters_sweeps_only_its_own(tmp_path, monkeypatch):
    monkeypatch.setattr(atomic_file, '_SWEPT', set())
    path = tmp_path / 'a[1].json'
    old = time.time() - atomic_file.STALE_S - 60
    mine, theirs = tmp_path / 'a[1].json.7-0123abcd.tmp', tmp_path / 'a1.json.7-0123abcd.tmp'
    for item in (mine, theirs):
        item.write_text('part', encoding='utf-8')
        os.utime(item, (old, old))
    atomic_file.write_text(path, 'x')
    assert not mine.exists() and theirs.exists()


def test_the_default_temporary_file_is_the_writers_own(tmp_path):
    path = tmp_path / 'x.glsl'
    first, second = atomic_file.temporary(path), atomic_file.temporary(path)
    assert first != second and first.parent == tmp_path and first.suffix == '.tmp'
    assert first.name.startswith(f'x.glsl.{os.getpid()}-')


def test_a_given_temporary_file(tmp_path):
    path, temp = tmp_path / '12.json', tmp_path / '12.json.tmp'
    atomic_file.write_text(path, '{}', temp=temp)
    assert path.read_text(encoding='utf-8') == '{}' and not temp.exists()


def _holder(path, seconds):
    """Another process with `path` open (Python opens without FILE_SHARE_DELETE: no replace until it
    closes it); returns once it holds it."""
    code = ('import sys, time\n'
            'f = open(sys.argv[1], "rb")\n'
            'print("open", flush=True)\n'
            'time.sleep(float(sys.argv[2]))\n')
    holder = subprocess.Popen([sys.executable, '-c', code, str(path), str(seconds)], stdout=subprocess.PIPE,
                              text=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    assert holder.stdout.readline().strip() == 'open'
    return holder


@pytest.mark.skipif(os.name != 'nt', reason="Windows' sharing rules")
def test_a_file_another_process_holds_is_replaced_once_it_lets_go(tmp_path):
    path = tmp_path / 'state.json'
    path.write_text('old', encoding='utf-8')
    holder = _holder(path, 0.4)
    try:
        atomic_file.write_text(path, 'new', tries=200, wait_s=0.025)      # up to 5 s
    finally:
        holder.wait(30)
    assert path.read_text(encoding='utf-8') == 'new' and [p.name for p in tmp_path.iterdir()] == ['state.json']


@pytest.mark.skipif(os.name != 'nt', reason="Windows' sharing rules")
def test_a_file_held_too_long_keeps_the_old_content(tmp_path):
    path = tmp_path / 'state.json'
    path.write_text('old', encoding='utf-8')
    holder = _holder(path, 30)
    try:
        with pytest.raises(PermissionError):
            atomic_file.write_text(path, 'new', tries=3, wait_s=0.001)
        with pytest.raises(PermissionError):
            atomic_file.write_text(path, 'new')                           # tries=1: no retry
    finally:
        holder.kill()
        holder.wait(30)
    assert path.read_text(encoding='utf-8') == 'old' and [p.name for p in tmp_path.iterdir()] == ['state.json']
