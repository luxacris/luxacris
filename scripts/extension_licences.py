# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The licence texts Lux Acris for the browser carries inside its own folder, wherever it ships: the installer's
edge-extension folder (build_installer.py), the release's extension zip (build_release.py) and the Firefox build
(build_firefox_extension.py). So the folder a browser loads holds the text of every licence its files name: in
their first lines (SPDX), or in REUSE.toml for the icons (tests/test_licence.py checks TEXTS against both).
The icons' own licence, icons/LICENSE.txt, is one of the extension's files already."""

# {path inside the extension folder: repository path}
TEXTS = {'LICENSES/GPL-3.0-or-later.txt': 'LICENSES/GPL-3.0-or-later.txt',
         'LICENSES/GPL-3.0-only.txt': 'LICENSES/GPL-3.0-only.txt',            # processing/deband.js
         'LICENSES/Apache-2.0.txt': 'LICENSES/Apache-2.0.txt',                # restore.js, double.js, sharpen.js
         'LICENSES/CC-BY-4.0.txt': 'LICENSES/CC-BY-4.0.txt',                  # icons/README.md
         'LICENSES/LicenseRef-LuxAcris-Logo.txt': 'LICENSES/LicenseRef-LuxAcris-Logo.txt',     # icons/app-*.png
         'NOTICE': 'NOTICE'}                       # the Apache-2.0 parts' notice (Apache-2.0, section 4(d))


def clashes(names):
    """The extension's own files (paths inside its folder) where a text goes: a TEXTS name in any case (Windows'
    file systems ignore it), a file named as a texts' folder (LICENSES), or a file inside a folder named as a text
    (NOTICE/x). A build stops on any, since a text would replace one of its files or could not be written."""
    texts = {name.casefold() for name in TEXTS}
    taken = texts | {name.rsplit('/', 1)[0].casefold() for name in TEXTS if '/' in name}

    def clash(path):
        parts = path.casefold().split('/')
        return '/'.join(parts) in taken or any('/'.join(parts[:i]) in texts for i in range(1, len(parts)))
    return sorted({path for path in (str(name).replace('\\', '/') for name in names) if clash(path)})
