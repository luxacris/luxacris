# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The plugins' WGSL for the browser extension's picture processing (docs/dev/browser-processing.md).

Each plugin's browser script (edge-extension/processing/<plugin>.js) is generated from the player's
own generator, found through luxacris.plugin_shaders.REGISTRY, by the plugin's WGSL module
(luxacris.web_<plugin>), which carries the plugin's licence. The scripts are checked in, because the
extension ships as files; `tests/test_browser_shaders.py` fails when one differs from what this
module makes now. It also writes the identity of the processing code into content.js (`const scripts`), which
keys the page's stored timings and failures: a digest of the scripts the page runs for processing.

    python -m luxacris.browser_shaders           # rewrite the scripts and the identity
    python -m luxacris.browser_shaders --check   # exit 1 when one is stale
"""
import argparse
import hashlib
import importlib
import json
from pathlib import Path
import re
import sys

from . import plugin_shaders

ROOT = Path(__file__).resolve().parents[1]
EXTENSION = ROOT / 'edge-extension'
FOLDER = EXTENSION / 'processing'
# The identity in content.js, left out of what it identifies.
BUILD = re.compile(r"(const scripts = ')([0-9a-f]*)(';)")
# plugin -> its WGSL module under luxacris
WGSL_MODULES = {'denoise': 'web_denoise', 'deband': 'web_deband', 'restore': 'web_restore', 'double': 'web_double', 'sharpen': 'web_sharpen',
                'upscale': 'web_rescale', 'downscale': 'web_rescale'}


def script(plugin):
    """The text of the plugin's browser script."""
    web = importlib.import_module(f'luxacris.{WGSL_MODULES[plugin]}')
    gen = plugin_shaders.module(plugin)
    if plugin == 'double':
        from .config import RescalePolicy
        return web.script(gen, RescalePolicy().double_above)
    return web.script(gen)


def path(plugin):
    return FOLDER / f'{plugin}.js'


def stale():
    """The plugins whose checked-in script differs from script()."""
    out = []
    for plugin in WGSL_MODULES:
        try:
            current = path(plugin).read_text(encoding='utf-8')
        except OSError:
            current = None
        if current != script(plugin):
            out.append(plugin)
    return out


def processing_files():
    """The extension's files the page runs for processing, as shared.js lists them: its content scripts and
    stages."""
    shared = (EXTENSION / 'shared.js').read_text(encoding='utf-8')
    marker = 'globalThis.LuxAcrisPackages = '
    processing = json.JSONDecoder().raw_decode(shared[shared.index(marker) + len(marker):])[0]['processing']
    return [*processing['content'], *processing['stages'].values()]


def build(texts=None):
    """The identity of the processing code: a digest of processing_files(), each as `texts` gives it
    ({extension-relative name: text}) or as checked in, content.js's own identity left out."""
    digest = hashlib.sha256()
    for name in processing_files():
        text = (texts or {}).get(name)
        text = BUILD.sub(r'\1\3', text if text is not None else (EXTENSION / name).read_text(encoding='utf-8'))
        digest.update(f'{name}\n{len(text)}\n{text}'.encode('utf-8'))
    return digest.hexdigest()[:16]


def written_build():
    """The identity content.js holds."""
    return BUILD.search((FOLDER / 'content.js').read_text(encoding='utf-8'))[2]


def write_build():
    """Writes build() into content.js, its line endings kept."""
    content, value = FOLDER / 'content.js', build()
    with open(content, encoding='utf-8', newline='') as f:
        text = f.read()
    with open(content, 'w', encoding='utf-8', newline='') as f:
        f.write(BUILD.sub(lambda m: m[1] + value + m[3], text, count=1))


def untranslated():
    """plugin -> why its script keeps it off in the browser (the player's GLSL could not be
    translated), for the plugins whose WGSL module can say so."""
    out = {}
    for plugin, name in WGSL_MODULES.items():
        web = importlib.import_module(f'luxacris.{name}')
        why = web.untranslated(plugin_shaders.module(plugin)) if hasattr(web, 'untranslated') else None
        if why:
            out[plugin] = why
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--check', action='store_true', help='only report stale scripts (exit 1)')
    args = parser.parse_args(argv)
    off = untranslated()
    for plugin, why in off.items():
        print(f'off in the browser: {plugin}: {why}', file=sys.stderr)
    if args.check:
        found = [path(plugin) for plugin in stale()]
        if written_build() != build():
            found.append(FOLDER / 'content.js')
        for file in found:
            print(f'stale: {file.relative_to(ROOT)}')
        return 1 if found or off else 0
    FOLDER.mkdir(parents=True, exist_ok=True)
    for plugin in WGSL_MODULES:
        path(plugin).write_text(script(plugin), encoding='utf-8', newline='\n')
        print(path(plugin).relative_to(ROOT))
    write_build()
    return 1 if off else 0


if __name__ == '__main__':
    sys.exit(main())
