# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Run every publication guard of this tree with one command (docs/dev/testing.md, "The publication guards").

    python scripts/publication_guards.py              # the guards, on the tree as it is (tracked and new files)
    python scripts/publication_guards.py --history    # also the secrets guard over every commit of every branch
                                                      # (secrets only: the other guards read the tree as it is)
    python scripts/publication_guards.py -- -x        # arguments after -- go to pytest

The guards (GUARDS), each as its own docstring says: secrets; invisible characters, controls and text that is not
UTF-8; the clean-text guard's generic forms (a profile folder under a name that is not a placeholder, a machine
name, a note cited by its date or item number, a relative link that does not resolve, a run ID as the weights'
version); the IDs from before Lux Acris (by their digests) and the brand's rules; licence lines (with
`reuse lint` where the reuse tool is installed); the pictures (by folder and listed digest, and the pictures
pages embed). These guards hold no private word: they check generic forms only. The history is read for secrets alone: the published repository starts from one fresh
first commit of a tree every guard passed, so no earlier commit is published.
Exit code: pytest's, or 1 when the history scan finds something. The history scan prints commit, path and what
was found, never the text itself.
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GUARDS = ('tests/test_secrets.py', 'tests/test_invisible_chars.py', 'tests/test_clean_text.py',
          'tests/test_old_names.py', 'tests/test_brand.py', 'tests/test_licence.py', 'tests/test_shipped_images.py')


def history():
    """The secrets guard's patterns over every commit (tests/test_secrets.py, scan_history)."""
    sys.path.insert(0, str(ROOT / 'tests'))
    import test_secrets
    found = test_secrets.scan_history(ROOT)
    for line in found:
        print(line)
    print(f'history: {len(found)} secrets in {_commits()} commits')
    return 1 if found else 0


def _commits():
    out = subprocess.run(['git', '-C', str(ROOT), 'rev-list', '--all', '--count'], capture_output=True, text=True)
    return out.stdout.strip() or '?'


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    extra = argv[argv.index('--') + 1:] if '--' in argv else []
    own = argv[:argv.index('--')] if '--' in argv else argv
    unknown = [a for a in own if a != '--history']
    if unknown:
        sys.exit(f'publication_guards.py: unknown arguments {unknown} (see its docstring)')
    code = subprocess.run([sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider', *GUARDS, *extra],
                          cwd=ROOT).returncode
    if '--history' in own:
        found = history()
        code = code or found
    return code


if __name__ == '__main__':
    sys.exit(main())
