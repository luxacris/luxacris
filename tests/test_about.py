# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""About (version, mpv build, licences, source offer) and the User guide window (luxacris.about)."""
import json
from pathlib import Path

import pytest
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import QApplication

from luxacris import about
from luxacris.config import ROOT


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication([])


def fragments(document):
    block = document.begin()
    while block.isValid():
        it = block.begin()
        while not it.atEnd():
            if it.fragment().isValid():
                yield it.fragment()
            it += 1
        block = block.next()


def test_a_run_from_source_lists_the_repository_licences_and_says_where_its_source_is(qapp):
    names = [name for name, _ in about.licence_files(ROOT)]
    assert names[:2] == ['LICENSE', 'NOTICE'] and 'LICENSES/GPL-3.0-or-later.txt' in names
    dialog = about.AboutDialog(None, 'Lux Acris', ROOT, mpv='')
    try:
        assert dialog.windowTitle() == 'About Lux Acris'
        assert dialog.version.text().startswith('Version ') and dialog.version.text().endswith('mpv build not found')
        assert dialog.list.item(0).text() == 'Source code' and dialog.offer.text() == 'Source code' and str(ROOT) in dialog.text.toPlainText()
        dialog.list.setCurrentRow(1)
        assert 'GNU GENERAL PUBLIC LICENSE' in dialog.text.toPlainText()
    finally:
        dialog.deleteLater()


def test_an_installed_copy_shows_its_licenses_folder_with_the_source_offer_first(qapp, tmp_path):
    licenses = tmp_path / 'Licenses'
    (licenses / 'PySide6').mkdir(parents=True)
    (licenses / 'PySide6' / 'LICENSE').write_text('Qt', encoding='utf-8')
    (licenses / 'THIRD-PARTY-NOTICES.txt').write_text('notices', encoding='utf-8')
    (licenses / about.OFFER).write_text('Source code offer', encoding='utf-8')
    mpv = tmp_path / 'mpv' / 'mpv.exe'
    mpv.parent.mkdir()
    (mpv.parent / 'luxacris-install.json').write_text(json.dumps({'release': '20261107'}), encoding='utf-8')
    assert about.mpv_build(str(mpv)) == '20261107' and about.mpv_build(str(tmp_path / 'none.exe')) is None
    dialog = about.AboutDialog(None, 'Lux Acris for the browser', tmp_path, mpv=str(mpv))
    try:
        assert dialog.windowTitle() == 'About Lux Acris for the browser'
        assert dialog.version.text().endswith('mpv build 20261107') and dialog.offer.text() == 'Source code offer'
        assert [dialog.list.item(i).text() for i in range(dialog.list.count())] == [
            about.OFFER, 'PySide6/LICENSE', 'THIRD-PARTY-NOTICES.txt']
        assert dialog.text.toPlainText() == 'Source code offer'
        dialog.list.setCurrentRow(2)
        assert dialog.text.toPlainText() == 'notices'
        dialog.offer.click()
        assert dialog.list.currentRow() == 0 and dialog.text.toPlainText() == 'Source code offer'
    finally:
        dialog.deleteLater()


def test_the_guide_renders_its_pages_and_images_and_says_what_this_copy_lacks(qapp, tmp_path, monkeypatch):
    from conftest import background_window
    window = about.GuideWindow(None, ROOT)
    background_window(window)            # off-screen, never activated: the view needs its size
    window.resize(700, 600)
    window.show()
    try:
        assert not window.note.text()
        assert window.browser.source().toLocalFile().endswith('docs/user-guide.md')
        assert 'Lux Acris user guide' in window.browser.toPlainText()
        image = window.browser.document().resource(about.QTextDocument.ResourceType.ImageResource,
                                                   QUrl('user-guide/main-window.png'))
        assert image is not None and not image.isNull() and image.width() > window.browser.viewport().width()
        # pictures fit the view: nothing scrolls sideways
        assert window.browser.document().idealWidth() <= window.browser.viewport().width()
        # links in the guide's accent colour, not the application palette's
        links = [f.charFormat() for f in fragments(window.browser.document()) if f.charFormat().anchorHref()]
        assert links and all(form.foreground().color().name() == about.QColor(about.T.ACCENT_TEXT).name()
                             for form in links)
        window.follow(QUrl('user-guide/troubleshooting.md'))
        assert window.browser.source().toLocalFile().endswith('user-guide/troubleshooting.md')
        assert window.back.isEnabled()
        window.follow(QUrl('missing-page.md'))
        assert window.note.text() == about.MISSING_PAGE
        window.back.click()                  # the warning goes with the page it was about
        assert not window.note.text() and window.browser.source().toLocalFile().endswith('docs/user-guide.md')
        opened = []
        monkeypatch.setattr(about.QDesktopServices, 'openUrl', opened.append)
        window.follow(QUrl('https://github.com/yt-dlp/yt-dlp'))
        assert [u.toString() for u in opened] == ['https://github.com/yt-dlp/yt-dlp']
        # a section of another page, and of this one
        window.follow(QUrl('user-guide/install.md'))
        assert window.browser.verticalScrollBar().value() == 0
        window.follow(QUrl('../user-guide.md#picture-settings'))
        bar = window.browser.verticalScrollBar()
        assert window.browser.source().toLocalFile().endswith('docs/user-guide.md') and bar.value() > 0
        assert window.browser.document().idealWidth() <= window.browser.viewport().width()   # fit again on loading
        at = bar.value()
        window.follow(QUrl('#the-i-overlay-what-is-playing-and-how'))
        assert bar.value() > at
        window.back.click()                  # back to the section the link was in
        assert bar.value() == at and window.browser.source().fragment() == 'picture-settings'
        window.start.click()
        assert window.browser.source().toLocalFile().endswith('docs/user-guide.md') and not window.note.text()
    finally:
        window.close()
        window.deleteLater()
    missing = about.GuideWindow(None, tmp_path)
    try:
        assert missing.note.text() == about.MISSING_GUIDE
    finally:
        missing.deleteLater()


def test_the_guide_finds_words_in_the_page_shown(qapp, monkeypatch):
    from conftest import background_window
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    window = about.GuideWindow(None, ROOT)
    background_window(window)            # off-screen, never activated
    window.resize(700, 600)
    window.show()

    def paused():                        # the pause in typing that searches (a busy run may be slower)
        for _ in range(250):
            if not window.typing.isActive():
                break
            QTest.qWait(20)
        assert not window.typing.isActive()

    def typed(text):
        window.find.setText(text)
        paused()

    def shown(current, of):
        assert window.current == current and len(window.matches) == of
        assert window.count.text() == (f'{current + 1} of {of}' if current >= 0 else '')
        assert window.find.accessibleDescription() == (window.count.text() or window.note.text())

    try:
        browser, bar = window.browser, window.browser.verticalScrollBar()
        word = 'replaygain'                  # 'ReplayGain' in the page: any case; far down, more than once
        count = browser.toPlainText().casefold().count(word)
        assert count >= 3
        QTest.keyClick(browser, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
        assert window.focusWidget() is window.find
        window.find.setText(word)            # not on every letter: after a pause
        assert window.typing.isActive() and window.matches == []
        paused()
        shown(0, count)
        assert bar.value() > 0 and len(browser.extraSelections()) == count and not window.note.text()
        assert browser.textCursor().position() == window.matches[0].selectionStart()
        assert 0 <= browser.cursorRect().top() < browser.viewport().height()       # in view
        window.follow(QUrl('#the-menus'))                       # a section of this page keeps them
        shown(0, count)
        assert len(browser.extraSelections()) == count
        # Enter goes to the next place, never to the window's buttons
        clicks = []
        window.start.setDefault(True)
        window.start.clicked.connect(lambda: clicks.append('Contents'))
        window.back.clicked.connect(lambda: clicks.append('Back'))
        QTest.keyClick(window.find, Qt.Key.Key_Return)
        shown(1, count)
        QTest.keyClick(window.find, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
        shown(0, count)
        assert clicks == []
        QTest.keyClick(browser, Qt.Key.Key_F3, Qt.KeyboardModifier.ShiftModifier)    # round past the start
        shown(count - 1, count)
        QTest.keyClick(browser, Qt.Key.Key_F3)                  # and past the end
        shown(0, count)
        # typing goes on from the place gone to; none found says so
        QTest.keyClick(window.find, Qt.Key.Key_Return)
        typed(word + 'x')
        assert window.matches == [] and window.note.text() == about.NOT_FOUND and not browser.extraSelections()
        assert window.count.text() == '' and window.find.accessibleDescription() == about.NOT_FOUND
        typed(word)
        shown(1, count)
        assert not window.note.text()
        window.find.setText(word.upper())    # Enter before the pause: the text typed, from the place gone to
        QTest.keyClick(window.find, Qt.Key.Key_Return)
        assert not window.typing.isActive()
        shown(1, count)
        # high contrast: the system's selection colours on the place gone to, the others underlined
        monkeypatch.setattr(about, 'high_contrast', lambda: True)
        window.mark()
        marks = browser.extraSelections()
        highlight = window.palette().color(about.QPalette.ColorRole.Highlight)
        assert [m.format.background().color() == highlight for m in marks] == [i == 1 for i in range(count)]
        assert [m.format.fontUnderline() for m in marks] == [i != 1 for i in range(count)]
        monkeypatch.undo()
        QTest.keyClick(window.find, Qt.Key.Key_Escape)          # clears the field at once; the window stays
        assert window.find.text() == '' and window.isVisible() and not browser.extraSelections()
        assert window.count.text() == ''
        # another page: its places, found from its start
        typed('yt-dlp')                     # found on from the place gone to, far down this page
        QTest.keyClick(window.find, Qt.Key.Key_Return)
        assert window.current > 1
        window.follow(QUrl('user-guide/install.md'))
        assert window.at == -1 and window.current == -1 and window.matches
        assert len(browser.extraSelections()) == len(window.matches) and window.count.text() == ''
        QTest.keyClick(window.find, Qt.Key.Key_Return)
        assert window.current == 0
        QTest.keyClick(window.find, Qt.Key.Key_Escape)
        QTest.keyClick(window.find, Qt.Key.Key_Escape)          # with the field empty, Esc closes the window
        assert not window.isVisible()
    finally:
        window.close()
        window.deleteLater()


@pytest.mark.parametrize('contrast', [False, True], ids=['colours', 'high-contrast'])
def test_every_section_a_link_goes_to_is_drawn_whole(qapp, monkeypatch, contrast):
    """A link to a section reloads the page; every paragraph then in view has its lines (Qt's part-at-a-time
    layout left some with none, a stretch of headings with nothing under them), and after Back and a resize;
    in high contrast too, where links keep the system's colours."""
    from conftest import background_window
    monkeypatch.setattr(about, 'high_contrast', lambda: contrast)
    window = about.GuideWindow(None, ROOT)
    background_window(window)
    window.resize(860, 820)
    window.show()

    def settle():
        for _ in range(30):
            qapp.processEvents()

    def undrawn():
        browser = window.browser
        layout = browser.document().documentLayout()
        top = browser.verticalScrollBar().value()
        bottom = top + browser.viewport().height()
        block, missing = browser.document().begin(), []
        while block.isValid() and layout.blockBoundingRect(block).y() <= bottom:
            rect = layout.blockBoundingRect(block)
            if block.text().strip() and block.layout().lineCount() == 0 and rect.bottom() >= top - 1:
                missing.append(block.text()[:40])
            block = block.next()
        return missing

    try:
        text = (ROOT / 'docs' / 'user-guide.md').read_text(encoding='utf-8')
        sections = [line.split('](#', 1)[1].split(')', 1)[0] for line in text.split('## Contents', 1)[1]
                    .split('\n## ', 1)[0].splitlines() if line.startswith('- [') and '](#' in line]
        assert len(sections) >= 10
        for section in sections:
            window.follow(QUrl('#' + section))
            settle()
            assert window.browser.verticalScrollBar().value() > 0 or section == sections[0]
            assert undrawn() == [], section
        window.browser.backward()
        settle()
        assert undrawn() == []
        window.resize(640, 820)
        settle()
        assert undrawn() == []
    finally:
        window.close()
        window.deleteLater()


def test_paragraphs_keep_their_space_on_every_page_under_the_players_pixel_font(qapp):
    """The players' style sheet sets the font in pixels; Qt's Markdown import spaces paragraphs by the
    font's point size, so pages after the first ran their paragraphs together. The page font stays in
    points (the same size on screen) and every page keeps the first page's space."""
    from conftest import background_window
    style = qapp.styleSheet()
    qapp.setStyleSheet('QWidget { font-size: 14px; }')       # as player_ui.STYLE: TYPE_BODY in pixels
    window = None
    try:
        window = about.GuideWindow(None, ROOT)
        background_window(window)
        window.resize(860, 820)
        window.show()
        qapp.processEvents()

        def spacing():
            document = window.browser.document()
            block = document.begin()
            while block.isValid() and not block.textList():     # the first item of the Contents
                block = block.next()
            return block.blockFormat().topMargin(), block.blockFormat().bottomMargin()

        font = window.browser.document().defaultFont()
        assert font.pixelSize() == -1 and font.pointSizeF() == pytest.approx(14 * 72 / window.browser.logicalDpiY())
        first = spacing()
        assert first[0] > 0 and first[1] > 0
        for target in ('#the-menus', 'user-guide/install.md', '../user-guide.md#contents'):
            window.follow(QUrl(target))
            qapp.processEvents()
            if window.browser.source().fileName() == 'install.md':     # another page: its own items, spaced
                assert min(spacing()) > 0, target
            else:
                assert spacing() == first, target
        window.browser.backward()
        qapp.processEvents()
        assert spacing() == first
    finally:
        if window is not None:
            window.close()
            window.deleteLater()
        qapp.setStyleSheet(style)


def test_headings_are_named_as_github_names_them():
    assert about.slug('The I overlay: what is playing, and how') == 'the-i-overlay-what-is-playing-and-how'
    assert about.slug('Picture settings') == 'picture-settings' and about.slug('Start playing ') == 'start-playing'


def test_every_page_and_section_the_guide_links_ships_with_it(tmp_path, monkeypatch):
    """The build ships the guide's files (build_installer.GUIDE_FILES) where the window looks for them; each
    local link of the guide's own pages resolves in them, a section link to a heading of its page."""
    import re
    monkeypatch.syspath_prepend(str(ROOT / 'scripts'))
    import build_installer
    shipped = set()
    for entry in build_installer.GUIDE_FILES:
        path = ROOT / entry
        shipped |= {p.resolve() for p in path.rglob('*') if p.is_file()} if path.is_dir() else {path.resolve()}
    staged = build_installer.write_guide(tmp_path, ROOT)
    assert {(ROOT / p).resolve() for p in staged} == shipped
    assert ROOT.joinpath(about.GUIDE).resolve() in shipped
    # PyInstaller's own reading of the --add-data pairs: each file lands at its repository path
    utils = pytest.importorskip('PyInstaller.building.utils')
    args = build_installer.guide_data(tmp_path)
    pairs = [tuple(value.rsplit(';', 1)) for value in args[1::2]]
    landed = {Path(dest).as_posix() for dest, _ in utils.format_binaries_and_datas(pairs)}   # (where, from)
    assert landed == {Path(p).as_posix() for p in staged}

    def headings(page):
        """The sections the window names on this page, as it renders it."""
        document = about.QTextDocument()
        document.setMarkdown(page.read_text(encoding='utf-8'))
        about.anchor_headings(document)
        return {name for f in fragments(document) for name in f.charFormat().anchorNames()}

    for page in (p for p in shipped if p.suffix == '.md'):
        # every heading renders (an HTML-like tag outside backticks cuts the rest of a page off)
        text = re.sub(r'```.*?```', '', page.read_text(encoding='utf-8'), flags=re.S)
        written = {about.slug(line.lstrip('#')) for line in text.splitlines() if re.match(r'#+ ', line)}
        assert written <= headings(page), (page.name, sorted(written - headings(page))[:3])
    pages = [p for p in shipped if p.suffix == '.md' and (p.name == 'user-guide.md' or p.parent.name == 'user-guide')]
    for page in pages:
        for link in re.findall(r'\]\(([^)\s]+)\)', page.read_text(encoding='utf-8')):
            if re.match(r'[a-z]+:', link):
                continue
            path, _, section = link.partition('#')
            target = (page.parent / path).resolve() if path else page
            if target.name in ('INSTALLER.md', 'CONTRIBUTING.md'):
                continue                    # not shipped: the window says so
            assert target in shipped, (page.name, link)
            if section and target.suffix == '.md':
                assert section in headings(target), (page.name, link)
    for page in (p for p in shipped if p.suffix == '.md'):
        # a page's pictures, as the window reads them, ship with it (it shows local files only)
        document = about.QTextDocument()
        document.setMarkdown(page.read_text(encoding='utf-8'))
        for picture in {f.charFormat().toImageFormat().name() for f in fragments(document)
                        if f.charFormat().isImageFormat()}:
            assert (page.parent / picture).resolve() in shipped, (page.name, picture)


def test_both_players_open_one_about_and_one_guide_window(qapp, monkeypatch):
    from PySide6.QtWidgets import QWidget
    monkeypatch.setattr(about, 'present', lambda window: window)     # never shown or activated in a test
    parent = QWidget()
    try:
        first = about.show_about(parent, 'Lux Acris')
        assert about.show_about(parent) is first
        guide = about.show_guide(parent)
        assert about.show_guide(parent) is guide
    finally:
        parent.deleteLater()
