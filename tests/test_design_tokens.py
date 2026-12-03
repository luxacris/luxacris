# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The proposed design tokens: valid colours, contrast targets met, and the
contrast table in docs/brand/design-code.md in sync with the tokens."""
import re
from pathlib import Path

from luxacris import design_tokens as T

DOC = Path(__file__).resolve().parents[1] / 'docs' / 'brand' / 'design-code.md'


def test_hex_tokens_are_valid():
    for name, value in vars(T).items():
        if name.isupper() and isinstance(value, str) and value.startswith('#'):
            assert re.fullmatch(r'#[0-9a-f]{6}', value), (name, value)


def test_contrast_ratio_reference_values():
    assert round(T.contrast_ratio('#ffffff', '#000000'), 2) == 21.0
    assert round(T.contrast_ratio('#777777', '#ffffff'), 2) == 4.48  # WCAG's well-known borderline grey
    assert T.contrast_ratio('#123456', '#123456') == 1.0


def test_every_pair_meets_its_target():
    failures = [row for row in T.contrast_table() if row[4] < row[5]]
    assert not failures, failures


def test_design_code_contrast_table_matches_tokens():
    text = DOC.read_text(encoding='utf-8')
    block = text.split('<!-- contrast:start -->')[1].split('<!-- contrast:end -->')[0]
    rows = []
    for line in block.strip().splitlines()[2:]:
        cells = [c.strip().strip('`') for c in line.strip().strip('|').split('|')]
        fg, fg_hex, bg, bg_hex, ratio, target, result = cells
        rows.append((fg, fg_hex, bg, bg_hex, float(ratio.removesuffix(':1')), 0 if target == '-' else float(target),
                     result))
    expected = [(fg, fh, bg, bh, ratio, target, 'exempt' if target == 0 else 'pass')
                for fg, fh, bg, bh, ratio, target in T.contrast_table()]
    assert rows == expected


def test_status_colours_are_not_brand_hues():
    import colorsys

    def hue(h):
        r, g, b = (int(h[i:i + 2], 16) / 255 for i in (1, 3, 5))
        return colorsys.rgb_to_hsv(r, g, b)[0] * 360

    brand = [hue(T.YELLOW_400), hue(T.ORANGE_500)]
    for status in (T.ERROR, T.WARNING, T.INFO, T.SUCCESS):
        for b in brand:
            d = abs(hue(status) - b) % 360
            assert min(d, 360 - d) >= 25, (status, b)
    for icon in (T.ERROR_ICON, T.WARNING_ICON, T.INFO_ICON, T.SUCCESS_ICON):
        assert icon.startswith('mdi6.')
