# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The shader file names of Restore, Deband, Downscale and Upscale carry a digest of the shader's text, and
the text costs 15-45 ms of Python to generate (measured). Each module
keeps the digest it found per input for the rest of the process: a later look for the same file
generates nothing, a file that is gone is generated again under the same name, and another
generator (a test's stand-in, a new build in the process) is never served the old name."""
from pathlib import Path

import pytest

from luxacris import downscale, pmp_deband, rca, upscale


def counting(monkeypatch, module, name='generate'):
    calls, real = [], getattr(module, name)

    def generate(*args, **kwargs):
        calls.append(args)
        return real(*args, **kwargs)
    monkeypatch.setattr(module, name, generate)
    return calls


def test_restore_generates_its_shader_once_per_process(tmp_path, monkeypatch):
    calls = counting(monkeypatch, rca)
    fmt = rca.VideoFormat(1920, 1080, 10)
    path = rca.shader_file(fmt, 'detail', tmp_path)
    assert rca.shader_file(fmt, 'detail', tmp_path) == path and len(calls) == 1
    # Another input is another text
    assert rca.shader_file(fmt, 'compressed', tmp_path) != path and len(calls) == 2
    # A file that is gone is written again, with the same name
    text = path.read_text(encoding='utf-8')
    path.unlink()
    assert rca.shader_file(fmt, 'detail', tmp_path) == path and path.read_text(encoding='utf-8') == text
    assert len(calls) == 3
    # Another generator is never served the first one's name
    monkeypatch.setattr(rca, 'generate', lambda *args, **kwargs: '// another build\n')
    assert rca.shader_file(fmt, 'detail', tmp_path) != path


def test_deband_names_its_shader_from_the_text_it_generated(tmp_path, monkeypatch):
    calls = counting(monkeypatch, pmp_deband)
    fmt = pmp_deband.VideoFormat(1920, 1080, 10)
    named = pmp_deband.shader_path(fmt, 'quality', tmp_path)
    assert not named.exists() and len(calls) == 1
    assert pmp_deband.shader_file(fmt, 'quality', tmp_path) == named and named.is_file() and len(calls) == 2
    assert pmp_deband.shader_file(fmt, 'quality', tmp_path) == named and len(calls) == 2
    assert pmp_deband.shader_path(fmt, 'quality', tmp_path) == named and len(calls) == 2
    named.unlink()
    assert pmp_deband.shader_file(fmt, 'quality', tmp_path) == named and named.is_file() and len(calls) == 3
    monkeypatch.setattr(pmp_deband, 'generate', lambda *args, **kwargs: '// another build\n')
    assert pmp_deband.shader_path(fmt, 'quality', tmp_path) != named


def test_downscale_generates_its_shader_once_per_process(tmp_path, monkeypatch):
    calls = counting(monkeypatch, downscale)
    path = downscale.shader_file('pq', tmp_path)
    assert downscale.shader_file('pq', tmp_path) == path and len(calls) == 1
    path.unlink()
    assert downscale.shader_file('pq', tmp_path) == path and path.is_file() and len(calls) == 2
    monkeypatch.setattr(downscale, 'generate', lambda trc: '// another build\n')
    assert downscale.shader_file('pq', tmp_path) != path


def test_new_restore_weights_in_a_running_player_make_a_new_shader(tmp_path, monkeypatch):
    """Restore's kept digest is keyed by its weights files (path, time, size) as well: weights replaced
    while the player runs are generated into a new shader at the next look, as before the memo."""
    import os
    import shutil
    from luxacris.rca import shader
    weights = tmp_path / 'weights'
    shutil.copytree(shader.WEIGHTS, weights)
    monkeypatch.setattr(shader, 'WEIGHTS', weights)
    calls = counting(monkeypatch, rca)
    fmt = rca.VideoFormat(1920, 1080, 8)
    path = rca.shader_file(fmt, 'detail', tmp_path / 'shaders')
    assert rca.shader_file(fmt, 'detail', tmp_path / 'shaders') == path and len(calls) == 1
    luma = weights / 'luma.json'
    stat = luma.stat()
    os.utime(luma, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10**9))
    assert rca.shader_file(fmt, 'detail', tmp_path / 'shaders') == path and len(calls) == 2    # same text
    assert rca.shader_file(fmt, 'detail', tmp_path / 'shaders') == path and len(calls) == 2


# ---------------------------------------------------------------- kept across launches (luxacris.shader_names)

def kept(monkeypatch):
    """The players' kept names, fresh, and nothing found in this process yet: a launch."""
    from luxacris import shader_names
    stores = shader_names.stores()
    for module, store in stores.items():
        monkeypatch.setattr(module, shader_names.slot(module), store)
    relaunch(monkeypatch)
    return stores


def relaunch(monkeypatch):
    """What a new process has not found yet: the digests each module keeps, the stores' maps."""
    from luxacris import shader_names
    monkeypatch.setattr(rca, '_DIGESTS', {})
    monkeypatch.setattr(pmp_deband, '_DIGESTS', {})
    monkeypatch.setattr(downscale, '_d0', {})
    for module in (rca, pmp_deband, downscale, upscale):
        store = getattr(module, shader_names.slot(module))
        if store is not None:
            monkeypatch.setattr(module, shader_names.slot(module), shader_names.Kept(store.plugin, store.modules,
                                                                                     store.files))


def test_kept_upscale_names_separate_the_renderers(tmp_path, monkeypatch):
    kept(monkeypatch)
    ref = upscale.shader_file(tmp_path)
    vk = upscale.shader_file(tmp_path, api='vulkan')
    dx = upscale.shader_file(tmp_path, api='d3d11')
    assert len({ref, vk, dx}) == 3
    for api, path in (('', ref), ('vulkan', vk), ('d3d11', dx)):
        assert upscale.shader_file(tmp_path, api=api) == path
        assert path.read_text(encoding='utf-8') == upscale.generate(api=api)


def test_a_later_launch_finds_each_shader_without_its_text(tmp_path, monkeypatch):
    """Restore, Deband, Downscale and Upscale: the first launch generates each text once (15-45 ms of
    Python each), a later one finds the same file by its kept name and generates nothing."""
    import time
    kept(monkeypatch)
    calls = {m: counting(monkeypatch, m) for m in (rca, pmp_deband, downscale, upscale)}
    restore = rca.VideoFormat(3840, 1600, 10)
    deband = pmp_deband.VideoFormat(3840, 1600, 10)

    def look():
        return (rca.shader_file(restore, 'detail', tmp_path), pmp_deband.shader_path(deband, 'quality', tmp_path),
                pmp_deband.shader_file(deband, 'compressed', tmp_path), downscale.shader_file('pq', tmp_path),
                upscale.shader_file(tmp_path), upscale.shader_file(tmp_path, {'p7': 0.75}))
    first = look()
    assert [len(c) for c in calls.values()] == [1, 2, 1, 2]
    assert len(set(first)) == 6
    assert {p.name for p in tmp_path.glob('names-*.json')} == {'names-restore.json', 'names-deband.json',
                                                              'names-downscale.json', 'names-upscale.json'}
    spent = []
    for _ in range(5):                  # five later launches: the fastest is the cost, not the other workers' load
        relaunch(monkeypatch)
        start = time.perf_counter()
        again = look()
        spent.append(time.perf_counter() - start)
        assert again == first and [len(c) for c in calls.values()] == [1, 2, 1, 2]
    # Measured on a fast PC: 1-2 ms for all six (the code and weights digests included)
    # against 80-90 ms generating them; the limit leaves room for a loaded machine
    assert min(spent) < 0.03, ', '.join(f'{s * 1000:.0f} ms' for s in spent)


def test_a_kept_name_is_never_served_to_another_build_or_other_inputs(tmp_path, monkeypatch):
    kept(monkeypatch)
    calls = counting(monkeypatch, rca)
    fmt = rca.VideoFormat(1920, 1080, 10)
    path = rca.shader_file(fmt, 'detail', tmp_path)
    # Other inputs: their own text
    relaunch(monkeypatch)
    assert rca.shader_file(fmt, 'compressed', tmp_path) != path and len(calls) == 2
    # Another build of the generator's code: generated again (its text gives the name)
    relaunch(monkeypatch)
    monkeypatch.setattr(rca.KEPT, '_code', 'another build')
    assert rca.shader_file(fmt, 'detail', tmp_path) == path and len(calls) == 3
    # A file that is gone is generated again under the same name
    relaunch(monkeypatch)
    path.unlink()
    assert rca.shader_file(fmt, 'detail', tmp_path) == path and path.is_file() and len(calls) == 4


def test_restore_kept_names_follow_its_weights_contents(tmp_path, monkeypatch):
    import shutil
    from luxacris.rca import shader
    weights = tmp_path / 'weights'
    shutil.copytree(shader.WEIGHTS, weights)
    monkeypatch.setattr(shader, 'WEIGHTS', weights)
    kept(monkeypatch)
    inputs = (rca.VideoFormat(1920, 1080, 8), 'detail', '', False)
    key = rca.KEPT.key(inputs)
    luma = weights / 'luma.json'
    luma.write_bytes(luma.read_bytes() + b' ')
    relaunch(monkeypatch)
    assert rca.KEPT.key(inputs) != key


def test_a_damaged_names_file_only_costs_a_generation(tmp_path, monkeypatch):
    kept(monkeypatch)
    calls = counting(monkeypatch, downscale)
    (tmp_path / 'names-downscale.json').write_text('{not json', encoding='utf-8')
    path = downscale.shader_file('hlg', tmp_path)
    relaunch(monkeypatch)
    assert downscale.shader_file('hlg', tmp_path) == path and len(calls) == 1


def luxacris_imports(module_name, seen=None):
    """The luxacris modules whose code `module_name` uses, transitively: each module it imports, at the
    top or inside a function, and for `from package import name` the submodule `name` (not the
    package's own __init__, whose code that import does not use)."""
    import ast
    import importlib.util
    from pathlib import Path

    def module(name):
        try:
            return name.startswith('luxacris.') and importlib.util.find_spec(name) is not None
        except ModuleNotFoundError:
            return False        # a name imported from a module, not a module
    seen = set() if seen is None else seen
    if module_name in seen:
        return seen
    seen.add(module_name)
    spec = importlib.util.find_spec(module_name)
    tree = ast.parse(Path(spec.origin).read_text(encoding='utf-8'))
    package = module_name if spec.submodule_search_locations else module_name.rpartition('.')[0]
    for node in ast.walk(tree):
        used = []
        if isinstance(node, ast.ImportFrom):
            base = node.module or ''
            if node.level:
                parts = package.split('.')
                base = '.'.join(parts[:len(parts) - node.level + 1] + ([base] if base else []))
            for alias in node.names:
                used.append(f'{base}.{alias.name}' if module(f'{base}.{alias.name}') else base)
        elif isinstance(node, ast.Import):
            used = [alias.name for alias in node.names]
        for name in used:
            if module(name):
                luxacris_imports(name, seen)
    return seen


# Modules a generator imports that shape no shader text, so no key digests them: a change in one
# leaves every name as it was. atomic_file: how a file is written (temporary file, replace), not what.
NO_TEXT = {'luxacris.atomic_file'}


def test_the_kept_names_cover_every_module_of_each_generator():
    """Each plugin's key digests the code of every luxacris module its generator imports that shapes
    its text (all but NO_TEXT): a change in any of them is another key (the doubler names its shaders
    the same way)."""
    from luxacris import shader_names
    roots = {shader_names.RESTORE_MODULES: 'luxacris.rca.shader', shader_names.DEBAND_MODULES: 'luxacris.pmp_deband.shader',
             shader_names.DOWNSCALE_MODULES: 'luxacris.downscale', shader_names.UPSCALE_MODULES: 'luxacris.upscale'}
    for modules, root in roots.items():
        needed = luxacris_imports(root) - NO_TEXT
        assert needed <= set(modules), sorted(needed - set(modules))
        assert not NO_TEXT & set(modules), sorted(NO_TEXT & set(modules))
    assert NO_TEXT <= luxacris_imports('luxacris.shader_write')     # still imported: the list is not stale


def test_only_the_players_entry_points_keep_names():
    """Importing the players keeps no names (a probe or test that imports them, or patches a
    generator, must never leave a name the user's player would trust); app.main and local_app.main
    install them."""
    import ast
    import subprocess
    import sys
    root = Path(__file__).resolve().parents[1]
    code = ('import luxacris.app, luxacris.local_app\n'
            'from luxacris import downscale, pmp_deband, rca, upscale\n'
            'print(rca.KEPT, pmp_deband.KEPT, downscale.K0, upscale.K0)')
    out = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, timeout=120, cwd=root,
                         creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    assert out.returncode == 0, out.stderr[-2000:]
    assert out.stdout.split() == ['None'] * 4
    for module in ('app', 'local_app'):
        tree = ast.parse((root / 'luxacris' / f'{module}.py').read_text(encoding='utf-8'))
        main = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'main')
        calls = {ast.unparse(node.func) for node in ast.walk(main) if isinstance(node, ast.Call)}
        assert 'shader_names.install' in calls, module


def test_a_kept_entry_that_is_not_a_digest_is_ignored(tmp_path, monkeypatch):
    """Only 12 hex digits are served: anything else in the names file costs a generation."""
    import json
    from luxacris import shader_names
    kept(monkeypatch)
    calls = counting(monkeypatch, downscale)
    path = downscale.shader_file('pq', tmp_path)
    names = tmp_path / 'names-downscale.json'
    entries = json.loads(names.read_text(encoding='utf-8'))
    names.write_text(json.dumps({key: '../../elsewhere' for key in entries}), encoding='utf-8')
    relaunch(monkeypatch)
    assert downscale.shader_file('pq', tmp_path) == path and len(calls) == 2
    assert all(len(v) == 12 for v in json.loads(names.read_text(encoding='utf-8')).values())
    store = shader_names.Kept('test', ())
    store.put(tmp_path, ('x',), 'not a digest')
    assert store.get(tmp_path, ('x',)) is None


def test_the_code_digest_is_the_code_at_install(monkeypatch):
    """A store digests its generator's code when it is made (install, as the player starts): the
    sources changing on disk later never key the running code's texts; without a code digest there
    is no key and nothing is kept."""
    from luxacris import shader_names
    store = shader_names.Kept('downscale', shader_names.DOWNSCALE_MODULES)
    key = store.key(('pq',))
    monkeypatch.setattr(shader_names, 'code_digest', lambda modules: pytest.fail('digested again'))
    assert store.key(('pq',)) == key

    def missing(modules):
        raise ImportError('gone')
    monkeypatch.setattr(shader_names, 'code_digest', missing)
    broken = shader_names.Kept('downscale', shader_names.DOWNSCALE_MODULES)
    with pytest.raises(ImportError):
        broken.key(('pq',))
    assert broken.get(Path('.'), ('pq',)) is None
