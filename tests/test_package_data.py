# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""A non-editable install (`pip install .`) holds every file the package reads: each tracked file of
luxacris/ that is not Python matches a glob of pyproject.toml's package-data, and every glob matches a file."""
import fnmatch
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(shutil.which('git') is None or not (ROOT / '.git').exists(),
                                reason='the file list comes from git')


def test_package_data_covers_every_data_file():
    globs = tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))['tool']['setuptools'][
        'package-data']['luxacris']
    names = subprocess.run(['git', '-C', str(ROOT), 'ls-files', '-z', 'luxacris'], capture_output=True,
                           check=True).stdout.decode('utf-8').split('\0')
    data = [name[len('luxacris/'):] for name in names if name and not name.endswith('.py')]
    assert data
    # package-data globs do not cross folders: a file in a sub-folder needs a glob of its own folder
    def matches(name, glob):
        return name.count('/') == glob.count('/') and fnmatch.fnmatchcase(name, glob)
    assert not [name for name in data if not any(matches(name, glob) for glob in globs)]
    assert not [glob for glob in globs if not any(matches(name, glob) for name in data)]
