# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The rows docs/user-guide.md names exist in the local player's menus.

What the guide names, in its local player part (before "The browser player window"):
- every menu path in bold, `**Video ▸ Refresh rate ▸ Sync video to the display**`: the block, then a
  row on each page, each but the last opening the next page;
- the menus table (`| Audio | Track (…), Night mode (…), … |`): each block's rows, comma-separated,
  a parenthesis after a name being its choices (a title that has one, `Passthrough (HDMI)`, is
  matched whole first);
- the Picture settings table: the Post-processing rows.
They are looked up in the live menu (a file playing, with tracks, chapters and a playlist), as the
user sees it. The rows the menus have that the guide never mentions are reported (a warning and
`unmentioned_rows()`), not failed: a page's own choices are its details."""
import re
import warnings
from pathlib import Path

import pytest
from PySide6.QtWidgets import QPushButton

from luxacris import local_speed, local_ui
from luxacris.local_disc import DiscsFeature
from luxacris.player_ui import MenuRow
from luxacris.step_slider import StepSlider
from test_local_player import CHAPTERS, load, make_window, media, no_display_probe, qapp  # noqa: F401

GUIDE = Path(__file__).resolve().parent.parent / 'docs' / 'user-guide.md'
LOCAL_PART_ENDS = '## The browser player window'
# Pages whose rows are the file's own (tracks, chapters, devices) or a playlist's videos: not rows the
# guide could name.
DISC_ROWS = tuple(DiscsFeature.PAGES.values())    # Edition, Title: rows of the Video block with a disc
CONTENT_PAGES = ('audio_track', 'sub_track', 'sub_second', 'device', 'chapters', 'editions', 'titles')


def local_part():
    text = GUIDE.read_text(encoding='utf-8')
    return text[:text.index(LOCAL_PART_ENDS)]


def bold_paths(text):
    """[(line, [segments])] of every bold `A ▸ B …` in ``text``."""
    paths = []
    for match in re.finditer(r'\*\*([^*]+?)\*\*', text, re.S):
        inner = ' '.join(match.group(1).split())
        if '▸' in inner:
            paths.append((text.count('\n', 0, match.start()) + 1, [part.strip() for part in inner.split('▸')]))
    return paths


def split_top(cell):
    """Comma-separated names at parenthesis depth 0."""
    parts, depth, start = [], 0, 0
    for i, ch in enumerate(cell):
        depth += ch == '('
        depth -= ch == ')'
        if ch == ',' and depth == 0:
            parts.append(cell[start:i])
            start = i + 1
    parts.append(cell[start:])
    return [p.strip() for p in parts if p.strip()]


def table(text, heading):
    """The rows of the first table after ``heading`` (a '## ' line) as lists of cells."""
    part = text[text.index(heading):]
    rows, started = [], False
    for line in part.splitlines()[1:]:
        if line.startswith('|'):
            started = True
            cells = [c.strip() for c in line.strip().strip('|').split('|')]
            if not set(cells[0]) <= set('-: '):
                rows.append(cells)
        elif started:
            break
    return rows[1:]     # without the header


def menu_table(text):
    """{block: [row names]} from the menus table (names stripped of their choices in parentheses
    unless the parenthesis is part of a title; see resolve)."""
    return {cells[0]: split_top(cells[1]) for cells in table(text, '## The menus')}


def picture_table(text):
    return [cells[0] for cells in table(text, '## Picture settings')]


class Menus:
    """The live local menu: a page's row titles, and the page a row opens."""

    def __init__(self, window):
        self.window, self.menu = window, window.settings_menu
        self.blocks = {name: page for page, name, _ in local_ui.BLOCKS}

    def rows(self, page):
        self.menu.options(page)
        return [b for b in self.menu.page_widgets(QPushButton) if isinstance(b, MenuRow) and not b.property('back')]

    def titles(self, page):
        titles = [b.property('title') for b in self.rows(page)]
        titles += [s.title for s in self.menu.page_widgets(StepSlider)]     # the step sliders: rows too
        if page == 'video' and self.menu.speed_control is not None:
            titles.insert(0, local_speed.TITLE)        # the inline control, the Video block's first entry
        return titles

    def opens(self, page, title):
        """The page the row ``title`` of ``page`` opens, or None."""
        row = next(b for b in self.rows(page) if b.property('title') == title)
        if not row.property('submenu'):
            return None
        row.click()
        opened = self.menu.page
        self.menu.show()
        return opened if opened != page else None

    def resolve(self, segments):
        """'' when the path exists, else what is missing."""
        page = self.blocks.get(segments[0])
        if page is None:
            return f'{segments[0]!r} is not a menu'
        for at, segment in enumerate(segments[1:], 1):
            if segment not in self.titles(page):
                return f'{segment!r} is not a row of {" ▸ ".join(segments[:at])}'
            if at < len(segments) - 1:
                page = self.opens(page, segment)
                if page is None:
                    return f'{segment!r} opens no page'
        return ''

    def has(self, page, name):
        """The row ``name`` on ``page``: whole, else without its last parenthesis (its choices), and
        so on; a disc's own rows (Edition, Title) as the disc feature names them."""
        titles = [*self.titles(page), *(DISC_ROWS if page == 'video' else ())]
        while True:
            if name in titles:
                return True
            if not name.endswith(')'):
                return False
            depth = 0
            for at in range(len(name) - 1, -1, -1):      # the last balanced parenthesis (it may nest)
                depth += (name[at] == ')') - (name[at] == '(')
                if depth == 0:
                    break
            name = name[:at].strip()

    def every_row(self):
        """{(page, title)} of the rows a user can reach, but the file's own content and the choices
        (a page's own details): the links, the switches and every row of a page whose rows all
        have an icon (local_ui.icon_rule)."""
        found, todo, seen = set(), list(self.blocks.values()), set()
        while todo:
            page = todo.pop()
            if page in seen:
                continue
            seen.add(page)
            for row in self.rows(page):
                title = row.property('title')
                if page in CONTENT_PAGES or (page.startswith('queue') and row.property('glyph') in (
                        'play', 'file-video-outline', 'folder-outline')):
                    continue
                if row.property('submenu') or row.isCheckable() or local_ui.icon_rule(page) == 'all':
                    found.add((page, title))
                if row.property('submenu'):
                    opened = self.opens(page, title)
                    if opened and opened not in seen:
                        todo.append(opened)
            self.menu.options(page)
            found.update((page, s.title) for s in self.menu.page_widgets(StepSlider))     # a setting of its own
        return found


@pytest.fixture
def menus(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    load(window, fake, files['Ep 1.mkv'], chapters=CHAPTERS)
    window.settings_menu.show()
    yield Menus(window)
    window.settings_menu.hide()
    window.close()


# The YouTube player's menu names, which the local part of the guide names beside the local ones
# (e.g. "**HDR ▸ SDR video** (**HDR output ▸ SDR video** in the YouTube player)"), looked up in the
# YouTube player's menu. Any other first segment is a menu the local player does not have.
YOUTUBE_MENUS = frozenset({'HDR output', 'Subtitles/CC'})


def test_every_menu_path_the_guide_names_exists(menus):
    paths = bold_paths(local_part())
    unknown = [f'line {line}: {" ▸ ".join(path)}: no menu {path[0]!r}' for line, path in paths
               if path[0] not in menus.blocks and path[0] not in YOUTUBE_MENUS]
    assert not unknown, '\n'.join(unknown)
    paths = [(line, path) for line, path in paths if path[0] in menus.blocks]
    assert len(paths) >= 8
    missing = [f'line {line}: {" ▸ ".join(path)}: {why}' for line, path in paths if (why := menus.resolve(path))]
    assert not missing, '\n'.join(missing)


@pytest.fixture
def youtube_menus(tmp_path, monkeypatch):
    """The YouTube player's live menu: its blocks are the rows of its main page."""
    from test_youtube_parity import make_youtube
    window = make_youtube(tmp_path, monkeypatch)
    window.settings_menu.show()
    menus = Menus(window)
    menus.blocks = {name: page for name, _, _, page in window.settings_menu.main_rows()}
    yield menus
    window.settings_menu.hide()
    window.close()


def test_every_youtube_menu_path_the_guide_names_exists(youtube_menus):
    assert YOUTUBE_MENUS <= set(youtube_menus.blocks)
    paths = [(line, path) for line, path in bold_paths(local_part()) if path[0] in YOUTUBE_MENUS]
    assert paths
    missing = [f'line {line}: {" ▸ ".join(path)}: {why}' for line, path in paths
               if (why := youtube_menus.resolve(path))]
    assert not missing, '\n'.join(missing)


def test_the_menus_table_names_rows_of_each_block(menus):
    blocks = menu_table(local_part())
    assert set(blocks) == set(menus.blocks)
    missing = []
    for block, names in blocks.items():
        page = menus.blocks[block]
        if page in ('queue', 'post'):       # described there in words; their rows are below
            continue
        for name in names:
            if not menus.has(page, name):
                missing.append(f'{block}: {name}')
    assert not missing, '\n'.join(missing)


def test_the_picture_table_names_the_post_processing_rows(menus):
    names = picture_table(local_part())
    assert len(names) >= 9
    missing = [name for name in names if not menus.has('post', name)]
    assert not missing, missing


def unmentioned_rows(menus, text=None):
    """The rows of the menus whose title the guide (all of it) never mentions."""
    text = ' '.join((text or GUIDE.read_text(encoding='utf-8')).split()).casefold()
    return sorted((page, title) for page, title in menus.every_row()
                  if title.rstrip('…').casefold() not in text)


def test_rows_the_guide_never_mentions_are_reported(menus):
    unmentioned = unmentioned_rows(menus)
    reached = menus.every_row()
    assert len(reached) > 60
    if unmentioned:
        warnings.warn('rows the user guide never mentions: '
                      + '; '.join(f'{page}: {title}' for page, title in unmentioned), UserWarning)


def test_a_row_the_menus_do_not_have_is_caught(menus):
    """The checks fail where they should: an old page name, a row on the wrong page, a link that is a
    switch, a guide that names nothing."""
    assert 'not a row of Audio' in menus.resolve(['Audio', 'Receiver'])
    assert 'not a row of Video ▸ Refresh rate' in menus.resolve(['Video', 'Refresh rate', 'Track'])
    assert 'opens no page' in menus.resolve(['Audio', 'Encode to Dolby Digital', 'Stereo'])
    assert "'Settings' is not a menu" in menus.resolve(['Settings', 'Audio'])
    assert menus.resolve(['Subtitles', 'Size and position', 'In black bars']) == ''
    assert not menus.has('audio', 'Audio output') and menus.has('audio', 'Passthrough (HDMI) (a, b (c))')
    assert bold_paths('**HDR\noutput ▸ SDR video** and **Video ▸ Colour profile**') == [
        (1, ['HDR output', 'SDR video']), (2, ['Video', 'Colour profile'])]
    assert len(unmentioned_rows(menus, 'nothing')) == len(menus.every_row())
