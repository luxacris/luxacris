# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""scripts/microsoft_runtime_terms.py: the licence terms of the Microsoft Visual C++ 2015 - 2022 Runtime as plain
text, made from the Word document Microsoft publishes them in (kept beside it, pinned in SOURCES.json)."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import microsoft_runtime_terms as terms  # noqa: E402


def test_the_kept_text_is_what_the_kept_document_makes(tmp_path, monkeypatch):
    """--check finds the shipped text byte for byte what the document makes, and a changed text not, leaving it
    as it is; a run writes the text."""
    assert terms.main(['--check']) == 0
    kept, out = terms.OUT.read_bytes(), tmp_path / 'made.txt'
    changed = kept.replace(b'You may install', b'You may not install', 1)
    out.write_bytes(changed)
    monkeypatch.setattr(terms, 'OUT', out)
    assert terms.main(['--check']) == 1 and out.read_bytes() == changed
    assert terms.main([]) == 0 and out.read_bytes() == kept
