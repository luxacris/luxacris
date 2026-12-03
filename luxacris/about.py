# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""About (version, mpv build, licences, the source offer) and the User guide, both players.

The installed copy reads its Licenses/ folder and the guide the build ships beside the core
(build_installer.GUIDE_FILES); a run from source reads the repository's texts and docs/."""
import json
from pathlib import Path
import re
import sys

from PySide6.QtCore import QEvent, Qt, QTimer, QUrl
from PySide6.QtGui import (QBrush, QColor, QDesktopServices, QFont, QImage, QKeySequence, QPalette, QPixmap,
                           QTextCharFormat, QTextCursor, QTextDocument)
from PySide6.QtWidgets import (QApplication, QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QPlainTextEdit, QPushButton, QSplitter, QTextBrowser, QTextEdit, QVBoxLayout)

from . import design_tokens as T
from .config import ROOT, MissingOverride, mpv_path
from .diagnostics import app_version
from .extension_setup import GUIDE_STYLE, high_contrast

GUIDE = Path('docs') / 'user-guide.md'
OFFER = 'LuxAcris-SOURCE-OFFER.txt'
# A run from source: the repository's own licence texts (the installed copy lists Licenses/).
SOURCE_TEXTS = ('LICENSE', 'NOTICE')
SOURCE = 'Source code'
SOURCE_NOTE = ('This copy runs from its source code: the folder it runs from holds every file of it.\n\n'
               'The licences: LICENSE and NOTICE, and LICENSES for the texts each file names in its '
               'SPDX line.')
# The brand is in the window's title only (docs/dev/names.md, once per screen).
SUMMARY = ('This player is free software under the GNU General Public License, version 3 or later. Its '
           'plugins Deband, Downscale, Motion, Upscale, Denoise and Chroma are under version 3 only; Restore, '
           'Double, Sharpen and Dither under the Apache License, Version 2.0; its documentation under CC BY '
           '4.0. It includes programs and libraries by others under their own licences, listed below with how '
           'to get the source code.')
MISSING_GUIDE = 'The user guide is missing from this copy. Reinstall the players to get it back.'
MISSING_PAGE = 'That page is not part of this copy of the guide.'
FIND = 'Find in this page'
FIND_TIP = 'Find in this page (Ctrl+F)'
NOT_FOUND = 'Not found in this page.'
COUNT = '{} of {}'
TYPING_MS = 150
STYLE = GUIDE_STYLE + f"""
QListWidget, QPlainTextEdit, QTextBrowser {{ background: {T.SURFACE_RAISED}; color: {T.TEXT_PRIMARY};
    border: 1px solid {T.SEPARATOR}; border-radius: 6px; }}
QListWidget:focus, QPlainTextEdit:focus, QTextBrowser:focus {{ border: 2px solid {T.FOCUS_RING}; }}
QListWidget::item:selected {{ background: {T.SURFACE_HOVER}; color: {T.TEXT_PRIMARY}; }}
"""


def docs_root(root=ROOT):
    """Where docs/ is: beside the frozen core's modules, or the repository."""
    return Path(getattr(sys, '_MEIPASS', root))


def installed(root=ROOT):
    """An installed copy: its Licenses/ holds the source offer (the repository's LICENSES, the same
    name to Windows, does not)."""
    return (Path(root) / 'Licenses' / OFFER).is_file()


def licence_files(root=ROOT):
    """[(name shown, path)] of the licence texts: the installed copy's Licenses/ (the source offer
    first), or the repository's LICENSE, NOTICE and LICENSES/*."""
    root = Path(root)
    folder = root / 'Licenses'
    if installed(root):
        files = sorted((p for p in folder.rglob('*') if p.is_file()),
                       key=lambda p: (p.name != OFFER, p.relative_to(folder).as_posix().lower()))
        return [(p.relative_to(folder).as_posix(), p) for p in files]
    files = [root / name for name in SOURCE_TEXTS if (root / name).is_file()]
    files += sorted((root / 'LICENSES').glob('*.txt'), key=lambda p: p.name.lower())
    return [(p.relative_to(root).as_posix(), p) for p in files]


def mpv_build(mpv=None):
    """The release of the mpv build in use (its luxacris-install.json), or None."""
    try:
        mpv = mpv if mpv is not None else mpv_path()
    except (MissingOverride, OSError):
        return None
    if not mpv:
        return None
    try:
        return str(json.loads((Path(mpv).parent / 'luxacris-install.json').read_text(encoding='utf-8'))['release'])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def read_text(path):
    try:
        return Path(path).read_text(encoding='utf-8', errors='replace')
    except OSError as exc:
        return f'This file cannot be read: {exc.strerror or exc}.'


def fit(dialog, parent, width, height):
    screen = (parent.screen() if parent is not None else None) or QApplication.primaryScreen()
    if screen is not None:
        available = screen.availableGeometry()
        dialog.resize(min(width, available.width() - 60), min(height, available.height() - 80))


class AboutDialog(QDialog):
    """About <product>: version, mpv build, the licences summary, every licence text and the source
    code offer (in the list, first in an installed copy)."""

    def __init__(self, parent=None, product='Lux Acris', root=ROOT, mpv=None):
        super().__init__(parent)
        self.root = Path(root)
        self.setWindowTitle(f'About {product}')
        if not high_contrast():
            self.setStyleSheet(STYLE)
        fit(self, parent, 820, 680)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(30, 24, 30, 24)
        outer.setSpacing(12)
        build = mpv_build(mpv)
        self.version = QLabel(f'Version {app_version()} · mpv build {build or "not found"}')
        self.version.setObjectName('step')
        self.version.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        outer.addWidget(self.version)
        summary = QLabel(SUMMARY)
        summary.setWordWrap(True)
        outer.addWidget(summary)
        self.files = licence_files(self.root)
        split = QSplitter()
        self.list = QListWidget()
        self.list.setAccessibleName('Licence texts')
        if not installed(self.root):
            self.list.addItem(SOURCE)
        for name, _ in self.files:
            self.list.addItem(name)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setAccessibleName('Licence text')
        self.text.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        split.addWidget(self.list)
        split.addWidget(self.text)
        split.setSizes([260, 520])
        outer.addWidget(split, 1)
        self.list.currentRowChanged.connect(self.show_row)
        row = QHBoxLayout()
        self.guide = QPushButton('User guide')
        self.guide.clicked.connect(lambda: show_guide(parent if parent is not None else self))
        self.offer = QPushButton('Source code offer' if installed(self.root) else SOURCE)
        self.offer.clicked.connect(lambda: self.list.setCurrentRow(0))
        close = QPushButton('Close')
        close.setObjectName('primary')
        close.clicked.connect(self.close)
        row.addWidget(self.guide)
        row.addWidget(self.offer)
        row.addStretch(1)
        row.addWidget(close)
        outer.addLayout(row)
        self.list.setCurrentRow(0)

    def show_row(self, row):
        offset = 0 if installed(self.root) else 1
        if row < offset:
            self.text.setPlainText(SOURCE_NOTE + f'\n\n{self.root}')
        elif 0 <= row - offset < len(self.files):
            self.text.setPlainText(read_text(self.files[row - offset][1]))
        else:
            self.text.clear()


class GuideBrowser(QTextBrowser):
    """The guide's view, its page font kept in points. Qt's Markdown import spaces paragraphs by the
    default font's point size, and the players' style sheet sets the font in pixels (no point size): every
    page after the first would run its paragraphs together."""

    def changeEvent(self, event):
        super().changeEvent(event)      # a new font becomes the document's (in pixels, from the style sheet)
        if event.type() == QEvent.Type.FontChange:
            in_points(self.document(), self.logicalDpiY())


def in_points(document, dpi):
    """The document's default font in points when it is given in pixels: the same size on screen."""
    font = document.defaultFont()
    if font.pointSizeF() <= 0 < font.pixelSize():
        font = QFont(font)
        font.setPointSizeF(font.pixelSize() * 72 / dpi)
        document.setDefaultFont(font)


class GuideWindow(QDialog):
    """The user guide (docs/user-guide.md and the pages it links), rendered from the shipped files;
    web links open in the browser."""

    def __init__(self, parent=None, root=None):
        super().__init__(parent)
        self.home = docs_root() / GUIDE if root is None else Path(root) / GUIDE
        self.setWindowTitle('User guide')
        if not high_contrast():
            self.setStyleSheet(STYLE)
        fit(self, parent, 900, 820)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 12, 16, 16)
        outer.setSpacing(8)
        row = QHBoxLayout()
        self.back = QPushButton('Back')
        self.start = QPushButton('Contents')
        row.addWidget(self.back)
        row.addWidget(self.start)
        self.note = QLabel()
        self.note.setObjectName('warning')
        self.note.setWordWrap(True)
        row.addWidget(self.note, 1)
        # Find in the page shown (Ctrl+F): typing goes to the first place from the current one, Enter or F3
        # the next, Shift+Enter or Shift+F3 the previous, round past either end; Esc clears the field.
        self.count = QLabel()           # "<n> of <m>": the place gone to of those found
        self.count.setObjectName('muted')
        row.addWidget(self.count)
        self.find = QLineEdit()
        self.find.setPlaceholderText(FIND)
        self.find.setAccessibleName(FIND)
        self.find.setToolTip(FIND_TIP)
        self.find.setClearButtonEnabled(True)
        self.find.setMinimumWidth(240)
        # a pause in typing searches (a letter alone has thousands of places on the guide's page)
        self.typing = QTimer(self)
        self.typing.setSingleShot(True)
        self.typing.setInterval(TYPING_MS)
        self.typing.timeout.connect(lambda: self.search(0))
        self.find.textChanged.connect(self.typed)
        self.find.installEventFilter(self)
        row.addWidget(self.find)
        outer.addLayout(row)
        self.matches = []               # the places the field's text is in the page shown
        self.current = -1               # the one gone to (an index of matches)
        self.at = -1                    # where that place starts in the page (-1: none yet)
        self.page = None                # the page shown (scheme, path): its sections are the same page
        self.browser = GuideBrowser()
        self.browser.setAccessibleName('User guide')
        self.browser.setOpenLinks(False)
        self._fit_width = None
        self.browser.anchorClicked.connect(self.follow)
        self.browser.sourceChanged.connect(self.loaded)
        self.browser.backwardAvailable.connect(self.back.setEnabled)
        self.back.setEnabled(False)
        self.back.clicked.connect(self.browser.backward)
        self.start.clicked.connect(self.go_home)
        outer.addWidget(self.browser, 1)
        self.browser.ensurePolished()   # the style sheet's font before the first page is read (GuideBrowser)
        self.go_home()

    def go_home(self):
        if self.home.is_file():
            self.note.clear()
            self.browser.setSource(QUrl.fromLocalFile(str(self.home)))
        else:
            self.browser.clear()
            self.note.setText(MISSING_GUIDE)

    def loaded(self, source):
        """A page shown (a link, Back, Contents): its headings become anchors, its pictures fit, and the
        view goes to the section the link names."""
        self.note.clear()
        page = (source.scheme(), source.path())
        if page != self.page:                   # another page: F3 or Enter finds in it from its start
            self.page, self.at = page, -1
        # the page is read again (a section of it too): its places are found again, the one gone to kept
        self.matches = self.places()
        starts = [match.selectionStart() for match in self.matches]
        self.current = starts.index(self.at) if self.at in starts else -1
        self.mark()
        self.find.setAccessibleDescription(self.count.text())
        anchor_headings(self.browser.document())
        if not high_contrast():
            colour_links(self.browser.document(), QColor(T.ACCENT_TEXT))
        self._fit_width = None
        self.fit_images()
        # Qt lays a long page out a part at a time; the changes above can leave paragraphs it never lays
        # out again, drawn as nothing after a link to a section (headings with no text under them): the
        # page is laid out anew before the view goes to the section.
        document = self.browser.document()
        document.markContentsDirty(0, document.characterCount())
        if source.fragment():
            self.browser.scrollToAnchor(source.fragment())

    def fit_images(self):
        """Each picture at most the view's width, in its own proportions (never larger than it is)."""
        document = self.browser.document()
        width = self.browser.viewport().width() - 2 * document.documentMargin() - 4
        if width == self._fit_width:
            return
        self._fit_width = width
        block = document.begin()
        while block.isValid():
            it = block.begin()
            while not it.atEnd():
                fragment = it.fragment()
                form = fragment.charFormat()
                if fragment.isValid() and form.isImageFormat():
                    image = form.toImageFormat()
                    picture = document.resource(QTextDocument.ResourceType.ImageResource, QUrl(image.name()))
                    # a picture Qt could not read comes back as its bytes: left as it is
                    size = picture.size() if isinstance(picture, (QPixmap, QImage)) and not picture.isNull() else None
                    if size is not None and size.width() > 0:
                        scale = min(1.0, max(1.0, width) / size.width())
                        image.setWidth(size.width() * scale)
                        image.setHeight(size.height() * scale)
                        cursor = QTextCursor(document)
                        cursor.setPosition(fragment.position())
                        cursor.setPosition(fragment.position() + fragment.length(), QTextCursor.MoveMode.KeepAnchor)
                        cursor.setCharFormat(image)
                it += 1
            block = block.next()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_images()

    def typed(self, text):
        """The field changed: searched after a pause in typing; emptied, its marks go at once."""
        if text:
            self.typing.start()
        else:
            self.typing.stop()
            self.search(0)

    def go(self, step):
        """Enter or F3 (``step`` 1), Shift+Enter or Shift+F3 (-1): text typed but not searched yet is
        searched first (its first place from the current one); else the next or previous place."""
        if self.typing.isActive():
            self.typing.stop()
            self.search(0)
        else:
            self.search(step)

    def search(self, step):
        """Go to the field's text in the page shown: ``step`` 0 the first place from the current one (as
        you type), 1 the next, -1 the previous, round past either end. Every place is marked, the one
        gone to in the accent; none says so."""
        text, at = self.find.text(), self.at
        self.matches, self.current, self.at = self.places(), -1, -1
        if not self.matches:                # none: the place gone to stays where typing goes on from
            self.at = at
            self.mark()
            self.note.setText(NOT_FOUND if text else '')
            self.find.setAccessibleDescription(self.note.text())
            return
        starts = [match.selectionStart() for match in self.matches]
        if step < 0:
            self.current = next((i for i in reversed(range(len(starts))) if starts[i] < at), len(starts) - 1)
        else:
            self.current = next((i for i, start in enumerate(starts) if start > at or (not step and start >= at)), 0)
        self.at = starts[self.current]
        self.note.clear()
        self.mark()
        self.find.setAccessibleDescription(self.count.text())
        place = QTextCursor(self.browser.document())
        place.setPosition(self.at)
        self.browser.setTextCursor(place)
        bar = self.browser.verticalScrollBar()      # the place a third of the way down the view
        bar.setValue(bar.value() + self.browser.cursorRect(place).top() - self.browser.viewport().height() // 3)

    def places(self):
        """Every place of the field's text in the page shown (any case), in order."""
        text, document = self.find.text(), self.browser.document()
        found, cursor = [], QTextCursor(document)
        while text:
            cursor = document.find(text, cursor)
            if cursor.isNull():
                break
            found.append(cursor)
        return found

    def mark(self):
        """Every place found marked, the one gone to in the accent; in high contrast the system's
        selection colours on that one, the others underlined. The count says which of how many."""
        contrast = high_contrast()
        if contrast:
            background = self.palette().color(QPalette.ColorRole.Highlight)
            foreground = self.palette().color(QPalette.ColorRole.HighlightedText)
        else:
            background, foreground = QColor(T.ACCENT), QColor(T.TEXT_ON_ACCENT)
        marks = []
        for i, match in enumerate(self.matches):
            mark = QTextEdit.ExtraSelection()
            mark.cursor = match
            if i == self.current:
                mark.format.setBackground(background)
                mark.format.setForeground(foreground)
            elif contrast:
                mark.format.setFontUnderline(True)
            else:
                mark.format.setBackground(QColor(T.SELECTION))
            marks.append(mark)
        self.browser.setExtraSelections(marks)
        self.count.setText(COUNT.format(self.current + 1, len(self.matches)) if self.current >= 0 else '')

    def eventFilter(self, watched, event):
        """In the find field Enter goes to the next place (Shift+Enter the previous), never to a button;
        Esc clears the field, and with it empty closes the window as anywhere else."""
        if watched is self.find and event.type() == QEvent.Type.KeyPress:
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.go(-1 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1)
                return True
            if event.key() == Qt.Key.Key_Escape and self.find.text():
                self.find.clear()
                return True
        return super().eventFilter(watched, event)

    def keyPressEvent(self, event):
        if event.matches(QKeySequence.StandardKey.Find):
            self.find.setFocus(Qt.FocusReason.ShortcutFocusReason)
            self.find.selectAll()
        elif event.matches(QKeySequence.StandardKey.FindNext):
            self.go(1)
        elif event.matches(QKeySequence.StandardKey.FindPrevious):
            self.go(-1)
        else:
            super().keyPressEvent(event)

    def follow(self, url):
        """A web link opens in the browser; a page of the guide here; one this copy lacks says so."""
        if url.scheme() in ('http', 'https', 'mailto'):
            QDesktopServices.openUrl(url)
            return
        target = self.browser.source().resolved(url) if url.isRelative() else url
        if target.isLocalFile() and Path(target.toLocalFile()).is_file():
            self.browser.setSource(target)      # another page, or a section of this one: Back returns here
        else:
            self.note.setText(MISSING_PAGE)


def slug(text):
    """A heading's anchor as the guide's links name it (GitHub's: lower case, punctuation dropped, spaces
    as hyphens)."""
    return re.sub(r'[^\w\- ]', '', text.strip().lower()).replace(' ', '-')


def anchor_headings(document):
    """Name each heading of a rendered Markdown page by its slug (Qt's import names none); a repeated
    one gets -1, -2 as GitHub's do."""
    seen = {}
    block = document.begin()
    while block.isValid():
        if block.blockFormat().headingLevel() > 0 and block.text().strip():
            name = slug(block.text())
            count = seen.get(name, 0)
            seen[name] = count + 1
            cursor = QTextCursor(document)
            cursor.setPosition(block.position())
            cursor.setPosition(block.position() + block.length() - 1, QTextCursor.MoveMode.KeepAnchor)
            form = QTextCharFormat()        # only the name: the heading's own look stays as it is
            form.setAnchor(True)
            form.setAnchorNames([name if not count else f'{name}-{count}'])
            cursor.mergeCharFormat(form)
        block = block.next()


def colour_links(document, colour):
    """Links in the guide's accent colour (Qt's Markdown import colours them from the application's
    palette, whatever the view's palette says)."""
    block = document.begin()
    while block.isValid():
        it = block.begin()
        while not it.atEnd():
            fragment = it.fragment()
            if fragment.isValid() and fragment.charFormat().anchorHref():
                cursor = QTextCursor(document)
                cursor.setPosition(fragment.position())
                cursor.setPosition(fragment.position() + fragment.length(), QTextCursor.MoveMode.KeepAnchor)
                form = QTextCharFormat()
                form.setForeground(QBrush(colour))
                cursor.mergeCharFormat(form)
            it += 1
        block = block.next()


def present(window):
    window.show()
    window.raise_()
    window.activateWindow()
    return window


def show_about(parent, product='Lux Acris'):
    """One About window per player window: reopening shows the existing one."""
    if getattr(parent, 'about_window', None) is None:
        parent.about_window = AboutDialog(parent, product)
    return present(parent.about_window)


def show_guide(parent):
    """One User guide window per player window: reopening shows it at the page it was left on."""
    if getattr(parent, 'guide_window', None) is None:
        parent.guide_window = GuideWindow(parent)
    return present(parent.guide_window)
