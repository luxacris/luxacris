# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Shader names kept across launches.

Restore's, Deband's, Downscale's and Upscale's file names carry a digest of the shader's text, so finding a
name means generating the text: 15-45 ms of Python per shader, up to about 200 ms on a loaded PC,
which the GUI thread spent at every launch for a waited-for warm-up job and for the player's own
shaders at a new video format. Each module already keeps the digests it generated for the rest of
the process; this keeps them on disk too, in the shader folder (`names-<plugin>.json`), keyed by a
digest of everything the text depends on: the generator's code (each module whose code shapes the
text: its source, or in a frozen build its compiled code, as the doubler names its shaders), its
weights files' contents and the shader's inputs. A later launch then finds the file by its name
without generating the text; another build, other weights or other inputs are another key, and a
file that is gone is generated again under the same name.

`install()` hands each module its store (the module's `KEPT`; Downscale's and Upscale's `K0`: their
modules keep to short names); the modules never import this one. Only the players' entry points
call it (`app.main`, `local_app.main`), with the code digests found then, so a probe or test that
imports the player, or patches a generator in its process, never leaves a name the user's player
would trust; tests/conftest.py keeps it off besides, except in the tests of this module.
The doubler names its shaders the same way with its own `_code_digest` (Apache-2.0, and in its own
digest: changing it would rename every Double shader), so the helper here is not shared with it.
"""
import hashlib
import importlib.util
import json
import marshal
from pathlib import Path
import re
import threading

from . import atomic_file

# At most this many names per plugin and folder (the most recent kept): each formats, sizes and
# presets one; a few hundred at most in use.
MAX_NAMES = 1024
DIGEST = re.compile(r'[0-9a-f]{12}')     # a kept digest: the modules name files by 12 hex digits


def code_digest(modules):
    """Digest of the modules' code: their sources, or in a frozen build (no .py files) their
    compiled code objects."""
    h = hashlib.sha256()
    for name in modules:
        spec = importlib.util.find_spec(name)
        h.update(name.encode())
        try:
            h.update(Path(spec.origin).read_bytes())
        except (OSError, TypeError):
            h.update(marshal.dumps(spec.loader.get_code(name)))
    return h.hexdigest()


class Kept:
    """The kept names of one plugin's shaders: get(directory, inputs) -> the text's digest or None,
    put(directory, inputs, digest). Safe from any thread; several processes may share a folder (the
    file is replaced whole, the last writer's entries win, and a lost entry only costs one
    generation)."""

    def __init__(self, plugin, modules, files=lambda: ()):
        self.plugin = plugin
        self.modules = tuple(modules)
        self.files = files          # the weights files the text depends on (paths), read when they change
        self.lock = threading.Lock()
        # The code as it is now, when the player starts (install), not at the first look: sources
        # changed on disk later (a checkout while it runs) never key the running code's texts
        try:
            self._code = code_digest(self.modules)
        except (OSError, ValueError, AttributeError, ImportError, TypeError):
            self._code = None       # no key, so no kept names: every text is generated as before
        self._file_digests = {}     # (path, mtime, size) -> sha256 of the contents
        self._maps = {}             # folder -> {key: digest}

    def _base(self):
        if self._code is None:
            raise ImportError(f'the code digest of {self.plugin} could not be found')
        parts = [self._code]
        for path in self.files():
            st = Path(path).stat()
            stamp = (str(path), st.st_mtime_ns, st.st_size)
            if stamp not in self._file_digests:
                self._file_digests[stamp] = hashlib.sha256(Path(path).read_bytes()).hexdigest()
            parts.append(self._file_digests[stamp])
        return parts

    def key(self, inputs):
        with self.lock:
            base = self._base()
        return hashlib.sha256(json.dumps([*base, repr(inputs)]).encode()).hexdigest()[:32]

    def _path(self, directory):
        return Path(directory) / f'names-{self.plugin}.json'

    def _read(self, directory):
        try:
            data = json.loads(self._path(directory).read_text(encoding='utf-8'))
            if not isinstance(data, dict):
                return {}
            # Only what a module would have written: an entry that is not a digest is ignored
            return {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, str) and DIGEST.fullmatch(v)}
        except (OSError, ValueError, AttributeError):
            return {}

    def _map(self, directory):
        folder = str(Path(directory))
        if folder not in self._maps:
            self._maps[folder] = self._read(directory)
        return self._maps[folder]

    def get(self, directory, inputs):
        """The digest a shader of `inputs` got from this build's generator, or None."""
        try:
            key = self.key(inputs)
        except (OSError, ValueError, AttributeError, ImportError):
            return None
        with self.lock:
            return self._map(directory).get(key)

    def __call__(self, directory, inputs, digest):
        """put(): Downscale's module keeps to short names (its generator says nothing)."""
        self.put(directory, inputs, digest)

    def put(self, directory, inputs, digest):
        """Keep the digest of a text just generated from `inputs` (merged with the file's entries)."""
        try:
            key = self.key(inputs)
        except (OSError, ValueError, AttributeError, ImportError):
            return
        if not DIGEST.fullmatch(str(digest)):
            return
        with self.lock:
            names = self._map(directory)
            if names.get(key) == digest:
                return
            names.update(self._read(directory))
            names.pop(key, None)
            names[key] = digest
            while len(names) > MAX_NAMES:
                names.pop(next(iter(names)))
            path = self._path(directory)
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                atomic_file.write_text(path, json.dumps(names))
            except OSError:
                pass


# The modules whose code shapes each plugin's text (tests/test_shader_names.py checks the lists
# against each generator's imports).
RESTORE_MODULES = ('luxacris.rca', 'luxacris.rca.shader', 'luxacris.rca.glsl', 'luxacris.rca.mma', 'luxacris.doubler.glsl',
                   'luxacris.doubler.shader', 'luxacris.hook_gate', 'luxacris.shader_write')
DEBAND_MODULES = ('luxacris.pmp_deband', 'luxacris.pmp_deband.shader', 'luxacris.pmp_deband.kernels',
                  'luxacris.pmp_deband.glsl', 'luxacris.hook_gate', 'luxacris.shader_write')
DOWNSCALE_MODULES = ('luxacris.downscale', 'luxacris.shader_write')
UPSCALE_MODULES = ('luxacris.upscale', 'luxacris.shader_write')


def stores():
    """{module: its Kept store}: Restore (with its weights files), Deband, Downscale and Upscale."""
    from . import downscale, pmp_deband, rca, upscale
    from .rca import shader as restore
    return {rca: Kept('restore', RESTORE_MODULES,
                      lambda: [restore.WEIGHTS / f'{name}.json' for name in (restore.LUMA_NET, restore.CHROMA_NET)]),
            pmp_deband: Kept('deband', DEBAND_MODULES),
            downscale: Kept('downscale', DOWNSCALE_MODULES), upscale: Kept('upscale', UPSCALE_MODULES)}


def slot(module):
    """The module's attribute for its store."""
    return 'K0' if module.__name__ in ('luxacris.downscale', 'luxacris.upscale') else 'KEPT'


def install():
    """Give Restore, Deband, Downscale and Upscale their kept names (the players' entry points call
    this as they start; their code digests are found now)."""
    for module, store in stores().items():
        if getattr(module, slot(module), None) is None:
            setattr(module, slot(module), store)


def prime():
    """What a launch's first names and Restore's compile classes read (each store's code and weights
    digests, Restore's feature buffers at its class sizes), found on the player's shader worker as
    the player starts rather than on the GUI thread at the first video (16 ms alone; 80 ms with the
    weights read cold). Errors are left to the first look."""
    try:
        from . import downscale, pmp_deband, rca, upscale
        for module in (rca, pmp_deband, downscale, upscale):
            store = getattr(module, slot(module), None)
            if store is not None:
                store.key(())
        for width, height in rca.CLASS_SIZES:
            for sub in ((2, 2), (2, 1)):
                rca.compile_class(rca.VideoFormat(width, height, 8, sub))
    except Exception:       # noqa: BLE001 -- the first look meets it again and says so
        pass
