# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Local player widgets: home page list and the local settings menu's layout."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from PySide6.QtCore import QCoreApplication, QEvent, QSize, Qt
from PySide6.QtGui import QFont, QFontInfo, QImage, QPainter, QResizeEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from luxacris import design_tokens as T
from luxacris.local_library import Entry
from luxacris.local_ui import HomePage, LocalSettingsMenu
from luxacris.player_ui import SettingsMenu


class FakeLibrary:
    def __init__(self, paths):
        self.entries = [Entry(path=p, size=1, position=60, duration=600) for p in paths]

    def recent(self, limit=12):
        return self.entries[:limit]

    def take(self, paths):
        taken = {e.path: e for e in self.entries if e.path in paths}
        self.entries = [e for e in self.entries if e.path not in taken]
        return taken

    def put_back(self, taken):
        self.entries.extend(taken.values())


def home(paths):
    QApplication.instance() or QApplication([])
    window = SimpleNamespace(library=FakeLibrary(paths))
    page = HomePage(window)
    return page, window


def test_refresh_selects_the_newest_entry():
    page, window = home(['C:/a.mkv', 'C:/b.mkv', 'C:/c.mkv'])
    try:
        page.refresh()
        page.list.setCurrentRow(1)
        # Ctrl+W: the closed file moves to the top of the list and is selected.
        window.library.entries.insert(0, window.library.entries.pop(1))
        page.refresh()
        assert page.list.currentRow() == 0 and page.list.current_path() == 'C:/b.mkv'
    finally:
        page.deleteLater()


def test_remove_selects_the_next_entry_and_list_fits_its_rows():
    page, window = home([f'C:/{n}.mkv' for n in 'abcd'])
    try:
        page.refresh()
        items_height = sum(page.list.item(i).sizeHint().height() for i in range(4))
        assert page.list.maximumHeight() == items_height + 2 * page.list.frameWidth()
        page.list.setCurrentRow(2)
        page.remove('C:/c.mkv')
        assert page.list.current_path() == 'C:/d.mkv'
        page.list.setCurrentRow(2)
        page.remove('C:/d.mkv')
        assert page.list.current_path() == 'C:/b.mkv'
    finally:
        page.deleteLater()


@pytest.fixture
def recent_page():
    from conftest import background_window, styled_app
    app = styled_app()
    page, _ = home(['C:/gyp/Film.mkv'])
    try:
        background_window(page)
        page.resize(800, 710)
        page.refresh()
        page.show()
        app.processEvents()
        yield page
    finally:
        page.close()
        page.deleteLater()


def test_recent_row_type_survives_stylesheet_changes(recent_page):
    view = recent_page.list
    item = view.item(0)
    row = view.itemWidget(item)

    def check(families):
        expected_family = QFontInfo(QFont(families)).family()
        for label in (row.name, row.folder, row.remaining):
            assert label.fontInfo().family() == expected_family
            assert label.font().families() == families
        for label, (size, weight) in ((row.name, T.TYPE_BODY_STRONG), (row.folder, T.TYPE_CAPTION)):
            assert label.font().pixelSize() == size
            assert label.font().weight() == weight
            assert label.height() == label.fontMetrics().height() + 2
        assert row.height() == row.sizeHint().height()
        assert view.maximumHeight() == item.sizeHint().height() + 2 * view.frameWidth()
        assert view.verticalScrollBar().maximum() == 0

    families = [T.FONT_FAMILY, T.FONT_FALLBACK]
    check(families)
    app = QApplication.instance()
    app.setStyleSheet(app.styleSheet())
    app.processEvents()
    check(families)

    # A change on a live row must reach both the list item and the single-row height cap.
    row.setStyleSheet('QWidget { font-family: "Times New Roman", serif; }')
    QCoreApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
    app.processEvents()
    check(["Times New Roman", "serif"])


def render_row(row, scale):
    image = QImage(row.size() * scale, QImage.Format.Format_RGB32)
    image.setDevicePixelRatio(scale)
    image.fill(Qt.GlobalColor.black)
    row.render(image)
    return image


@pytest.mark.parametrize('scale', (1.0, 1.25))
def test_recent_folder_and_time_left_share_a_baseline(recent_page, scale):
    row = recent_page.list.itemWidget(recent_page.list.item(0))
    row.remaining.setText(row.folder.shown())
    QApplication.processEvents()
    assert row.name.geometry().bottom() < row.folder.y()
    assert row.folder.geometry().bottom() < row.progress.y()
    image = render_row(row, scale)

    def ink_rows(label):
        return [y for y in range(round(row.folder.y() * scale), round(row.progress.y() * scale))
                if any(image.pixel(x, y) != image.pixel(image.width() - 1, y)
                       for x in range(round(label.x() * scale), round((label.x() + label.width()) * scale)))]

    folder, remaining = ink_rows(row.folder), ink_rows(row.remaining)
    assert folder and remaining
    assert (folder[0], folder[-1]) == (remaining[0], remaining[-1])


@pytest.mark.parametrize('scale', (1.0, 1.25))
def test_recent_folder_descenders_fit(recent_page, scale):
    row = recent_page.list.itemWidget(recent_page.list.item(0))
    folder = row.folder
    text = folder.shown()
    assert text.endswith('gyp')
    actual = render_row(row, scale)
    folder.setText('')
    assert actual != render_row(row, scale)
    # Draw an unclipped reference on the empty row, at the centre of a full caption line.
    height = folder.fontMetrics().height() + 2

    class Reference(QWidget):
        def paintEvent(self, event):
            painter = QPainter(self)
            painter.setFont(folder.font())
            painter.setPen(folder.color)
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text)

    reference = Reference(row)
    reference.setGeometry(folder.x(), folder.y() - 8, folder.width(), height + 16)
    reference.show()
    assert actual == render_row(row, scale)
    assert folder.height() == height


@pytest.fixture
def painted_text(monkeypatch):
    from luxacris import local_ui
    drawn = []

    class Painter(QPainter):
        def drawText(self, rect, flags, text):
            drawn.append((self.font(), text))
            return super().drawText(rect, flags, text)

    def grab(label):
        drawn.clear()
        label.grab()
        result, = drawn
        return result

    monkeypatch.setattr(local_ui, 'QPainter', Painter)
    return grab


def test_recent_name_paints_the_text_that_fits_its_font(recent_page, painted_text):
    from luxacris import local_ui
    name = 'Some.Long.Show.Name.S02E03.1080p.WEB-DL.DDP5.1.H.264-GROUP.mkv'
    recent_page.set_entries([Entry(path=f'C:/gyp/{name}', size=1)])
    label = recent_page.list.itemWidget(recent_page.list.item(0)).name
    for width in (170, 220, 299):
        label.setFixedWidth(width)
        font, text = painted_text(label)
        expected = local_ui.elided(label.fontMetrics(), name, width, 'S02E03')
        assert font == label.font()
        assert text == expected and 'S02E03' in text and '\u2026' in text
        assert label.fontMetrics().horizontalAdvance(text) <= width


def test_recent_folder_paints_the_path_that_fits_its_font(recent_page, painted_text):
    folder = Path('C:/Archive/' + 'Restored editions/' * 10 + 'Season finale')
    recent_page.set_entries([Entry(path=str(folder / 'Film.mkv'), size=1)])
    QApplication.processEvents()
    label = recent_page.list.itemWidget(recent_page.list.item(0)).folder
    metrics = label.fontMetrics()
    assert metrics.horizontalAdvance(str(folder)) > label.width()
    font, text = painted_text(label)
    assert font == label.font()
    assert metrics.horizontalAdvance(text) <= label.width()
    assert text == metrics.elidedText(str(folder), Qt.TextElideMode.ElideMiddle, label.width())


@pytest.fixture
def mixed_recent_page(recent_page):
    bluray = Entry(path='C:/Discs/Blue.iso', size=1, position=60, duration=120,
                   extras={'kind': 'bluray'}, verified=False)
    dvd = Entry(path='C:/Discs/Disc.iso', size=1, watched=True, extras={'kind': 'dvd'}, verified=False)
    recent_page.set_entries([bluray, *FakeLibrary([f'C:/Film{i}.mkv' for i in range(10)]).entries, dvd])
    QApplication.processEvents()
    return recent_page


def test_mixed_list_height_includes_the_watched_heading(mixed_recent_page):
    view = mixed_recent_page.list
    assert mixed_recent_page.heading is not None
    items_height = sum(view.item(i).sizeHint().height() for i in range(view.count()))
    assert view.maximumHeight() == items_height + 2 * view.frameWidth()


def test_mixed_list_scrolls_by_pixel_to_the_last_row(mixed_recent_page):
    view = mixed_recent_page.list
    assert view.verticalScrollMode() == view.ScrollMode.ScrollPerPixel
    bar = view.verticalScrollBar()
    assert bar.maximum() > 0
    bar.setValue(0)
    first = view.visualItemRect(view.item(0))
    assert view.viewport().rect().contains(first)
    bar.setValue(1)
    assert view.visualItemRect(view.item(0)).top() == first.top() - 1
    bar.setValue(bar.maximum())
    last = view.visualItemRect(view.item(view.count() - 1))
    assert view.viewport().rect().contains(last)


def test_disc_folder_lines_name_the_disc_kind(mixed_recent_page):
    view = mixed_recent_page.list
    for index, kind in ((0, 'Blu-ray'), (view.count() - 1, 'DVD')):
        row = view.itemWidget(view.item(index))
        assert row.folder.text.startswith(kind)


def test_disc_progress_lines_show_the_watched_state(mixed_recent_page):
    view = mixed_recent_page.list
    for index, color in ((0, T.ACCENT), (view.count() - 1, T.INK_400)):
        item = view.item(index)
        view.scrollToItem(item)
        row = view.itemWidget(item)
        assert row.rect().contains(row.progress.geometry())
        progress = row.grab(row.progress.geometry()).toImage()
        assert progress.pixelColor(2, progress.height() // 2).name() == color


def test_down_skips_the_watched_heading(mixed_recent_page):
    view = mixed_recent_page.list
    heading = view.row(mixed_recent_page.heading)
    assert heading == 11
    view.setCurrentRow(heading - 1)
    QTest.keyClick(view, Qt.Key.Key_Down)
    assert view.currentRow() == heading + 1


def test_a_long_episode_name_keeps_its_code_when_cut():
    QApplication.instance() or QApplication([])    # a worker may start with this test
    from luxacris.local_media import episode_text
    from luxacris.local_ui import ElidedLabel, RecentRow
    from luxacris.local_library import Entry
    assert episode_text('Show.Name.S02E03.1080p.mkv') == 'S02E03'
    assert episode_text('Show 2x03.mkv') == '2x03' and episode_text('Film (2019).mkv') == ''
    name = 'Some.Long.Show.Name.S02E03.1080p.WEB-DL.DDP5.1.H.264-GROUP.mkv'
    plain, kept = ElidedLabel(name), ElidedLabel(name, keep='S02E03')
    try:
        for label in (plain, kept):
            label.resize(220, label.height())
        assert 'S02E03' not in plain.shown()        # the middle is cut: the code went
        shown = kept.shown()
        assert 'S02E03' in shown and shown.startswith('Some.') and shown.endswith('\u2026')
        assert kept.fontMetrics().horizontalAdvance(shown) <= 220
        kept.resize(140, kept.height())               # less room: the name's start is cut too
        assert '\u2026S02E03' in kept.shown() and kept.fontMetrics().horizontalAdvance(kept.shown()) <= 140
        assert kept.shown().endswith('\u2026')
        # At every width the code stays whole, each cut is marked, nothing unmarked is dropped, and
        # the text fits once the code and two marks do: the code in the middle, at the start, at the
        # end, in the notice's words; 11 to 24 px (display scaling), bold and regular.
        from PySide6.QtGui import QFontMetrics
        from luxacris.local_ui import elided
        mark = '\u2026'
        texts = [name, 'S02E03 - The Very Long Episode Title That Goes On.mkv',
                 'A Very Long Show Name That Goes On And On S02E03',
                 'Removed from the list: The.Very.Long.Show.Name.S02E03.Episode.Title.2160p.UHD.mkv']
        for size in range(11, 25):
            for bold in (False, True):
                font = QFont()
                font.setPixelSize(size)
                font.setBold(bold)
                metrics = QFontMetrics(font)
                least = metrics.horizontalAdvance(mark + 'S02E03' + mark)
                roomier = False
                for text in texts:
                    at = text.find('S02E03')
                    before, after = text[:at], text[at + 6:]
                    for width in range(least, metrics.horizontalAdvance(text) + 2):
                        shown = elided(metrics, text, width, 'S02E03')
                        case = (size, bold, text[:12], width)
                        assert metrics.horizontalAdvance(shown) <= width, case
                        if shown == text:
                            continue
                        head, tail = shown.split('S02E03')
                        assert head == before or (before and head.endswith(mark)), case
                        assert tail == after or (after and tail.endswith(mark)), case
                        if not after:      # no mark after a code that ends the name: its room goes before
                            reserved = metrics.elidedText(before, Qt.TextElideMode.ElideRight, width
                                                          - metrics.horizontalAdvance('S02E03' + mark))
                            roomier = roomier or len(head) > len(reserved)
                    # just fits: whole (Qt's own cut takes a character there)
                    assert elided(metrics, text, metrics.horizontalAdvance(text), 'S02E03') == text, case
                assert roomier, (size, bold)
        kept.resize(2000, kept.height())
        assert kept.shown() == name
        row = RecentRow(Entry(path=f'C:/TV/{name}', size=1))
        assert row.name.keep == 'S02E03'
        row.deleteLater()
    finally:
        plain.deleteLater()
        kept.deleteLater()


def test_compact_header_on_small_windows():
    page, _ = home(['C:/a.mkv'])
    try:
        # Never shown (a hidden widget defers resize events), so deliver them directly.
        for size, compact in ((QSize(900, 560), True), (QSize(1280, 800), False)):
            page.resize(size)
            QApplication.sendEvent(page, QResizeEvent(size, QSize()))
            assert page.tagline.isHidden() == compact
    finally:
        page.deleteLater()


def test_local_menu_layout_attributes():
    assert LocalSettingsMenu.WIDTH == SettingsMenu.WIDTH == 430 and LocalSettingsMenu.ALIGN_VALUES
    assert not SettingsMenu.ALIGN_VALUES
    assert LocalSettingsMenu.TITLES['channels'] == 'Speaker layout'
