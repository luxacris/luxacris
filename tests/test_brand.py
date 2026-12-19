# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The Lux Acris names and the Breakout logo: shipped SVGs equal the brand sheet's, each icon
size from its own drawing, one icon everywhere (never the folder variant), the lockup drawn
from outlines, the extension's icons current, and "Lux Acris" once per surface. No old ID is left
in any file: tests/test_old_names.py."""
import json
from pathlib import Path
import re
import sys

import pytest

from luxacris import brand

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / 'docs' / 'brand' / 'svg'


@pytest.fixture(scope='module')
def qt():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_shipped_drawings_are_the_brand_files():
    for name in ('breakout.svg', 'breakout-16.svg', 'breakout-24.svg', 'breakout-32.svg'):
        assert (brand.ASSETS / name).read_bytes() == (DOCS / name).read_bytes(), name
    lockup = (DOCS / 'breakout-lockup-dark.svg').read_text(encoding='utf-8')
    assert (brand.ASSETS / brand.LOCKUP).read_text(encoding='utf-8') == brand.flat_lockup(lockup)
    # Only the standard mark ships: never the folder ("local") variant.
    # breakout.ico: the same mark, rendered by scripts/app_icon.py --assets (tests/test_app_identity.py).
    assert sorted(p.name for p in brand.ASSETS.iterdir()) == sorted(
        ['breakout.svg', 'breakout-16.svg', 'breakout-24.svg', 'breakout-32.svg', 'breakout-lockup-dark.svg',
         'breakout.ico'])
    for path in (ROOT / 'scripts/app_icon.py', ROOT / 'luxacris/brand.py', ROOT / 'installer/luxacris.iss',
                 ROOT / 'scripts/build_installer.py'):
        assert 'breakout-local' not in path.read_text(encoding='utf-8'), path


def test_each_icon_size_comes_from_its_own_drawing():
    drawing = {size: brand.mark_drawing(size).name for size in brand.ICON_SIZES}
    assert drawing == {16: 'breakout-16.svg', 20: 'breakout-24.svg', 24: 'breakout-24.svg', 32: 'breakout-32.svg',
                       40: 'breakout.svg', 48: 'breakout.svg', 64: 'breakout.svg', 96: 'breakout.svg',
                       128: 'breakout.svg', 256: 'breakout.svg'}
    assert brand.ICON_SIZES == (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)


def test_the_mark_renders_its_colours_at_every_size(qt):
    for size in brand.ICON_SIZES:
        image = brand.render_mark(size)
        assert (image.width(), image.height()) == (size, size)
        assert image.pixelColor(size // 8 if size > 16 else 2, size // 2).name() == '#111113'   # tile
        assert image.pixelColor(int(size * .8), int(size * .15)).name() in ('#ffd60a', '#fff0a0')  # beam
        # The hinted 16 px tile keeps its 1 px rim (#3c3c43) at the edge.
    assert brand.render_mark(16).pixelColor(0, 8).name() == '#3c3c43'

def test_the_window_icon_holds_every_size(qt):
    icon = brand.app_icon()
    assert {(s.width(), s.height()) for s in icon.availableSizes()} == {(s, s) for s in brand.ICON_SIZES}


def test_both_players_set_the_window_icon():
    for module in ('app.py', 'local_app.py', 'extension_setup.py'):
        text = (ROOT / 'luxacris' / module).read_text(encoding='utf-8')
        assert re.search(r'app\.setWindowIcon\(app_icon\(\)\)', text), module


def test_the_lockup_is_drawn_once_with_mark_and_wordmark(qt):
    label = brand.lockup_label(28)
    assert (label.width(), label.height()) == (round(28 * brand.LOCKUP_RATIO), 28)
    assert label.accessibleName() == 'Lux Acris' and label.text() == ''   # outlines, not a font
    image = label.pixmap().toImage()
    scale = image.width() / label.width()
    # The mark's tile on the left and the light wordmark on the right are both drawn.
    assert image.pixelColor(round(4 * scale), round(20 * scale)).name() == '#111113'
    wordmark = [image.pixelColor(x, y) for x in range(image.width() // 3, image.width(), 2)
                for y in range(0, image.height(), 2)]
    assert any(c.alpha() > 200 and c.name() == '#f5f5f7' for c in wordmark)


def test_the_lockup_ratio_is_the_lockups_viewbox():
    for path in (brand.ASSETS / brand.LOCKUP, DOCS / 'breakout-lockup-dark.svg', DOCS / 'breakout-lockup-light.svg'):
        width, height = map(float, re.search(r'viewBox="0 0 ([\d.]+) ([\d.]+)"', path.read_text(encoding='utf-8')).groups())
        assert height == 96 and width / height == brand.LOCKUP_RATIO, path


def test_the_lockup_reads_as_two_words_at_its_minimum_size(qt):
    """docs/brand/design-code.md section 6: at LOGO_MIN_LOCKUP_PX the word
    space is the one clear gap of 2 px or more in the wordmark, between "Lux" and "Acris", so the
    name never runs together into one word."""
    from luxacris.design_tokens import LOGO_MIN_LOCKUP_PX
    height = LOGO_MIN_LOCKUP_PX
    width = round(height * brand.LOCKUP_RATIO)
    image = brand.render_svg(brand.ASSETS / brand.LOCKUP, width, height)
    inked = [max(image.pixelColor(x, y).alpha() for y in range(height)) > 60 for x in range(width)]
    start = round(height * (96 + 26) / 96)       # the wordmark: after the 96-unit mark and the 26-unit gap
    word = inked[start:]
    first, last = word.index(True), len(word) - 1 - word[::-1].index(True)
    gaps, run = [], 0
    for x in range(first, last + 1):
        if word[x]:
            if run >= 2:
                gaps.append((x - run, run))
            run = 0
        else:
            run += 1
    assert len(gaps) == 1, gaps
    (at, size), = gaps
    assert 0.3 < (at + size / 2 - first) / (last - first) < 0.5, gaps    # "Lux" is the shorter word


def test_the_name_is_lux_acris_once_per_surface():
    """The name: "Lux Acris", two words, once on each surface a user reads:
    the extension's name and toolbar title, its popup heading, the installer's Information page;
    "Lux Acris for the browser" is the browser product."""
    assert (brand.BRAND, brand.PLAYER_NAME, brand.LOCAL_PLAYER_NAME) == (
        'Lux Acris', 'Lux Acris for the browser', 'Lux Acris')
    manifest = json.loads((ROOT / 'edge-extension/manifest.json').read_text(encoding='utf-8'))
    assert manifest['name'] == manifest['action']['default_title'] == brand.PLAYER_NAME
    assert brand.BRAND not in manifest['description']
    popup = (ROOT / 'edge-extension/popup.html').read_text(encoding='utf-8')
    body = popup.split('</style>', 1)[1]
    assert re.findall(r'<h2>(.*?)</h2>', body) == [brand.PLAYER_NAME] and body.count(brand.BRAND) == 1
    assert re.search(r'<title>(.*?)</title>', popup)[1] == brand.PLAYER_NAME
    info = (ROOT / 'installer/extension-setup.txt').read_text(encoding='utf-8')
    assert info.count(brand.BRAND) == 1
    controls = (ROOT / 'edge-extension/player-controls.js').read_text(encoding='utf-8')
    assert "switchLabel.textContent='Lux Acris'" in controls     # the switch beside YouTube's gear


# One word misreads: "Luxacris" is never text a user reads. The
# package and IDs are lower case (luxacris), file names and Windows IDs LuxAcris.
ONE_WORD = re.compile(r'\bLuxacris\b|\bLUXACRIS\b(?!_)|\bLux-Acris\b')


def test_the_name_is_never_one_word_in_user_text():
    found = []
    for name in [*USER_DOCS, *USER_FACING, 'installer/source-offer.txt', 'installer/mpv-source-offer.txt', 'games/reshade/INSTALL.txt',
                 'installer/luxacris.iss', 'docs/brand/design-code.md']:
        for number, line in enumerate((ROOT / name).read_text(encoding='utf-8').splitlines(), 1):
            if ONE_WORD.search(line):
                found.append((name, number, line.strip()[:60]))
    for path in sorted((ROOT / 'luxacris').rglob('*.py')):
        found += [(path.name, line, text[:60]) for line, text in quoted_strings(path) if ONE_WORD.search(text)]
    pages = sorted([*(ROOT / 'edge-extension').rglob('*.js'), *(ROOT / 'edge-extension').rglob('*.html')])
    found += [(path.name, text[:60]) for path in pages for text in extension_strings(path) if ONE_WORD.search(text)]
    assert not found, found
    assert ONE_WORD.search('Luxacris for the browser') and not ONE_WORD.search('LuxAcris-Setup-1.0-x64.exe')
    assert not ONE_WORD.search('luxacris.brand, LUXACRIS_INTEGRATION and LuxAcris.cmd')


def test_the_mark_label_is_the_mark_alone(qt):
    label = brand.mark_label(28)
    assert (label.width(), label.height()) == (28, 28)
    assert label.accessibleName() == 'Lux Acris' and label.text() == '' and label.objectName() == 'brand'
    image = label.pixmap().toImage()
    assert image.width() == image.height()                   # square: no wordmark beside it
    assert image.pixelColor(image.width() // 8, image.height() // 2).alpha() > 200


def test_the_brand_is_drawn_again_at_another_screens_scale(qt, monkeypatch):
    """Moved to a screen of another scale, the label draws its picture again at that scale."""
    from PySide6.QtCore import QEvent
    label = brand.lockup_label(28)
    monkeypatch.setattr(brand, 'screen_scale', lambda widget: 3.25)
    label.event(QEvent(QEvent.Type.DevicePixelRatioChange))
    assert label.drawn.devicePixelRatio() == 3.25 and label.drawn.width() == round(label.width() * 3.25)


def test_the_youtube_players_header_shows_the_mark_not_the_name():
    """The YouTube player's header (shown in its Open video
    dialog) keeps the small Breakout mark and drops the word; the name is in the window title.
    The local home page keeps the lockup."""
    app = (ROOT / 'luxacris/app.py').read_text(encoding='utf-8')
    assert 'header.addWidget(mark_label(28))' in app and 'lockup_label' not in app
    assert 'self.brand = lockup_label(44)' in (ROOT / 'luxacris/local_ui.py').read_text(encoding='utf-8')
    assert (brand.PLAYER_NAME, brand.LOCAL_PLAYER_NAME) == ('Lux Acris for the browser', 'Lux Acris')


def test_the_extension_icons_are_current_renders(qt):
    from PySide6.QtGui import QImage
    sys.path.insert(0, str(ROOT / 'scripts'))     # as test_app_identity and build_installer import it
    try:
        import app_icon
    finally:
        sys.path.remove(str(ROOT / 'scripts'))
    manifest = json.loads((ROOT / 'edge-extension/manifest.json').read_text(encoding='utf-8'))
    assert manifest['icons'] == {str(s): f'icons/app-{s}.png' for s in app_icon.EXTENSION_SIZES}
    assert manifest['action']['default_icon'] == {'16': 'icons/app-16.png', '32': 'icons/app-32.png'}
    for size in app_icon.EXTENSION_SIZES:
        shipped = QImage(str(ROOT / 'edge-extension' / manifest['icons'][str(size)]))
        fresh = QImage.fromData(app_icon.render(size))
        assert (shipped.width(), shipped.height()) == (size, size)
        worst = max(abs(getattr(shipped.pixelColor(x, y), c)() - getattr(fresh.pixelColor(x, y), c)())
                    for x in range(size) for y in range(size) for c in ('red', 'green', 'blue', 'alpha'))
        assert worst <= 8, f'app-{size}.png is stale: run python scripts/app_icon.py --extension'


# The user docs and the plugin pages, for the scans of one retired name (Chroma's below); link targets are
# skipped. Every old ID in every file is the old-IDs guard's (tests/test_old_names.py).
USER_DOCS = ['README.md', 'INSTALLER.md', 'COMPATIBILITY.md', 'CHANGELOG.md', 'CONTRIBUTING.md', 'PRIVACY.md',
             'ROADMAP.md', 'SECURITY.md', 'docs/user-guide.md', 'site/llms.txt',
             *sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / 'site').glob('*.html')),
             *sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / 'docs' / 'user-guide').glob('*.md')),
             *sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / 'docs' / 'plugins').glob('*.md')),
             *sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / '.github' / 'ISSUE_TEMPLATE').glob('*.yml'))]
SKIPPED = re.compile(r'\]\([^)]*\)')
# What a user reads of the extension and the installer's Information page.
USER_FACING = ['edge-extension/manifest.json', 'edge-extension/popup.html', 'installer/extension-setup.txt']


def quoted_strings(path):
    """String literals of a Python module (docstrings and comments excluded)."""
    import ast
    tree = ast.parse(path.read_text(encoding='utf-8'))
    docs = {id(node.body[0].value) for node in ast.walk(tree)
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and node.body and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
            yield node.lineno, node.value


def test_the_desktop_player_error_names_the_brand_once():
    """The native host's error shows on YouTube beside the player's switch: it says which
    player and names the brand once, as the Start menu folder to look in."""
    import ast
    tree = ast.parse((ROOT / 'luxacris/native_host.py').read_text(encoding='utf-8'))
    errors = [node.value for node in ast.walk(tree) if isinstance(node, ast.Constant)
              and isinstance(node.value, str) and node.value.startswith('Could not start the desktop player')]
    assert errors == ['Could not start the desktop player. Open Lux Acris for the browser from the Start menu, '
                      'or reinstall the players.']
    assert errors[0].count('Lux Acris') == 1


def test_no_youtube_in_product_extension_or_feature_names():
    """Names: "YouTube" (and "YT") stay out of the product's, the extension's and its
    features' names and headings; running text may say what happens on YouTube, and the host
    permissions name its sites."""
    named = re.compile(r'YouTube|\bYT\b')
    manifest = json.loads((ROOT / 'edge-extension/manifest.json').read_text(encoding='utf-8'))
    for text in (manifest['name'], manifest['action']['default_title'], manifest.get('short_name', '')):
        assert not named.search(text), text
    # The description is running text: it says the desktop player takes YouTube's videos only (the
    # content script runs there alone), and never names a feature after YouTube.
    assert manifest['description'].startswith('Play YouTube videos in the desktop player. On other sites,')
    assert manifest['content_scripts'][0]['matches'] == ['https://www.youtube.com/*', 'https://m.youtube.com/*']
    assert not re.search(r'for YouTube|YouTube (player|mode|switch)', manifest['description'])
    assert len(manifest['description']) <= 132   # the stores' limit
    popup = (ROOT / 'edge-extension/popup.html').read_text(encoding='utf-8')
    headings = re.findall(r'<h\d[^>]*>(.*?)</h\d>', popup) + re.findall(r'<title>(.*?)</title>', popup)
    options = re.findall(r'<option[^>]*>(.*?)</option>', popup)
    assert headings and not [text for text in headings + options if named.search(text)]
    controls = (ROOT / 'edge-extension/player-controls.js').read_text(encoding='utf-8')
    rows = re.findall(r"toggleRow\('([^']*)'", controls) + re.findall(r"\['attached','([^']*)'\]", controls)
    assert rows and not [text for text in rows if named.search(text)]
    iss = (ROOT / 'installer/luxacris.iss').read_text(encoding='utf-8')
    assert not [text for text in re.findall(r'Description: "([^"]*)"', iss) if named.search(text)]


def extension_strings(path):
    """The text of an extension page or script that a user can read: string and template
    literals (their ${…} code removed), and an HTML page's text outside its tags."""
    source = path.read_text(encoding='utf-8')
    if path.suffix == '.html':
        source = re.sub(r'<script\b.*?</script>', '', source, flags=re.S)
        yield from (text for text in re.split(r'<[^>]*>', source) if text.strip())
        yield from re.findall(r'(?:title|aria-label|alt|placeholder)="([^"]*)"', source)
        return
    source = re.sub(r'/\*.*?\*/', '', source, flags=re.S)
    source = re.sub(r'(?m)^\s*//.*$', '', source)
    for match in re.finditer(r"'((?:[^'\\\n]|\\.)*)'|\"((?:[^\"\\\n]|\\.)*)\"|`((?:[^`\\]|\\.)*)`", source):
        text = next(group for group in match.groups() if group is not None)
        yield re.sub(r'\$\{[^}]*\}', '', text)


# Chroma's name in earlier builds: "Best chroma", its choice "Best · detail", and
# "Best" alone where it named the plugin (· Best off, Best is off, Best runs).
OLD_CHROMA = re.compile(r'(?i:best[ _]chroma)|Best · detail|\bBest (?:off|is off|runs|·)')


def test_best_chroma_is_named_chroma_wherever_a_user_reads():
    """Best chroma is now Chroma, in full. No string of the players, page or script
    of the extension, generated shader header, menu page or user doc says the old name."""
    from luxacris import chroma
    found = []
    for path in sorted((ROOT / 'luxacris').rglob('*.py')):
        rel = path.relative_to(ROOT).as_posix()
        for line, text in quoted_strings(path):
            if OLD_CHROMA.search(text):
                found.append((rel, line, text[:60]))
    pages = sorted([*(ROOT / 'edge-extension').rglob('*.js'), *(ROOT / 'edge-extension').rglob('*.html')])
    found += [(path.relative_to(ROOT).as_posix(), text[:60]) for path in pages for text in extension_strings(path)
              if OLD_CHROMA.search(text)]
    for name in [*USER_DOCS, 'docs/local-player-menus.md', 'tests/fixtures/menu_pages.json']:
        for number, line in enumerate((ROOT / name).read_text(encoding='utf-8').splitlines(), 1):
            if OLD_CHROMA.search(SKIPPED.sub(' ', line)):
                found.append((name, number, line.strip()[:60]))
    for where in chroma.SITINGS:
        for double in (None, chroma.Double(1920, 1080, 1.6)):
            header = chroma.generate(where, double).split('//!')[0]
            assert '// Plugin: Chroma\n' in header
            found += [('shader', where, line) for line in header.splitlines() if OLD_CHROMA.search(line)]
    assert not found, found
    # the scan sees the old names, and not the Quality choice Best of the addresses
    assert all(OLD_CHROMA.search(text) for text in ('Best chroma off: x', 'Best · detail', '4:4:4 · Best off: x',
                                                    'Best is off for this video', 'best_chroma.py'))
    assert not any(OLD_CHROMA.search(text) for text in ('Quality Best', 'Best: the highest', 'Chroma · detail'))
