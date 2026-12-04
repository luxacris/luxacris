# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The home page: Open file…, Open folder… and Open URL…, the focus ring on
everything that takes the keyboard, and Continue watching apart from Watched."""
from PySide6.QtCore import QEvent, QPoint, QRect, QSize, Qt
from PySide6.QtGui import QColor, QFocusEvent, QFont, QResizeEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QBoxLayout

from luxacris import design_tokens as T, local_app
from luxacris.local_library import Library
from luxacris.local_ui import OPEN_FILE, OPEN_FOLDER, OPEN_URL
from test_local_player import make_window, media, no_display_probe, qapp  # noqa: F401
from test_local_queue import show, touch, wait_for  # noqa: F401

K = Qt.Key
WHITE = QColor(T.FOCUS_RING).rgb()


def resize(widget, size):
    """Resize a page that was never shown and deliver its resize event (a hidden widget defers it)."""
    old = widget.size()
    widget.resize(size)
    QApplication.sendEvent(widget, QResizeEvent(size, old))


def focus(widget, reason, kind=QEvent.Type.FocusIn):
    """The focus event Windows' focus would send: test windows never take the real focus
    (conftest background_window); the hidden-desktop test takes it for real."""
    QApplication.sendEvent(widget, QFocusEvent(kind, reason))
    QTest.qWait(10)


def test_three_open_buttons_with_one_name_each(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch)
    home = window.home
    asked = []
    monkeypatch.setattr(local_app.QFileDialog, 'getExistingDirectory', lambda *a: asked.append('folder') or '')
    monkeypatch.setattr(window, 'ask_url', lambda: asked.append('url'))
    monkeypatch.setattr(local_app.QFileDialog, 'getOpenFileName', lambda *a: asked.append('file') or ('', ''))
    try:
        assert [b.text() for b in home.open_buttons] == [OPEN_FILE, OPEN_FOLDER, OPEN_URL] == [
            'Open file…', 'Open folder…', 'Open URL…']
        assert [b.toolTip() for b in home.open_buttons] == ['Open file… (Ctrl+O)', 'Open folder… (Ctrl+F)',
                                                            'Open URL… (Ctrl+L)']
        assert home.url_button.accessibleName() == 'Open URL…'
        for button in home.open_buttons:
            button.click()
        assert asked == ['file', 'folder', 'url']
        # The right-click menus use the same names.
        menu = home.context_menu()
        assert [a.text().split('\t')[0] for a in menu.actions()][:3] == [OPEN_FILE, OPEN_FOLDER, OPEN_URL]
        menu.deleteLater()
        assert home.drop_hint.text() == 'or drop a file, a folder or a playlist here'
    finally:
        window.close()


def test_the_buttons_flow_under_each_other_in_a_narrow_window(tmp_path, monkeypatch):
    """Side by side where the column has room for the three buttons, one under another where it has not (a
    column held narrower than the buttons, as a larger text size makes it), side by side again once it has;
    at the window's minimum width every button stays whole on the page."""
    window, fake = make_window(tmp_path, monkeypatch)
    home = window.home
    column = home.column.parentWidget()
    row, under = QBoxLayout.Direction.LeftToRight, QBoxLayout.Direction.TopToBottom

    def resize(width):
        window.resize(width, 800)
        QTest.qWait(30)

    try:
        window.show()
        resize(1400)
        assert home.actions.direction() == row
        needed = sum(b.sizeHint().width() for b in home.open_buttons)
        least, most = column.minimumWidth(), column.maximumWidth()
        column.setMinimumWidth(0)
        column.setMaximumWidth(needed // 2)
        resize(1399)
        assert column.width() < needed
        assert home.actions.direction() == under
        assert [b.geometry().top() for b in home.open_buttons] == sorted(
            b.geometry().top() for b in home.open_buttons) and len({b.geometry().left() for b in home.open_buttons}) == 1
        column.setMinimumWidth(least)
        column.setMaximumWidth(most)
        resize(1400)
        assert home.actions.direction() == row
        resize(window.minimumWidth())
        page = home.rect()
        for button in home.open_buttons:
            assert page.contains(QRect(button.mapTo(home, QPoint(0, 0)), button.size())), button.text()
    finally:
        window.close()


def _ring_pixels(widget):
    """(white pixels along the top ring line, the image, its device pixel ratio)."""
    image = widget.grab().toImage()
    ratio = image.devicePixelRatio()
    y = int(1 * ratio)                                    # inside the 2 px ring
    edge = [image.pixel(x, y) for x in range(int(14 * ratio), image.width() - int(14 * ratio))]
    return sum(1 for p in edge if QColor(p).rgb() == WHITE), image, ratio


def test_the_focus_ring_is_outside_the_yellow_and_only_for_the_keyboard(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch)
    home = window.home
    try:
        window.show()
        QTest.qWait(30)
        button = home.open_button
        focus(button, Qt.FocusReason.TabFocusReason)
        assert button.ring_shown()
        ringed, image, ratio = _ring_pixels(button)
        assert ringed > image.width() // 2
        # The 2 px gap, then the yellow button: no white on either.
        middle = image.height() // 2
        assert QColor(image.pixel(image.width() // 2, int(3 * ratio))).rgb() != WHITE
        yellow = [QColor(image.pixel(x, middle)).name() for x in range(int(5 * ratio), int(12 * ratio))]
        assert set(yellow) <= {QColor(T.ACCENT).name(), QColor(T.ACCENT_HOVER).name()}
        focus(button, Qt.FocusReason.TabFocusReason, QEvent.Type.FocusOut)
        assert not button.ring_shown() and _ring_pixels(button)[0] == 0
        focus(button, Qt.FocusReason.MouseFocusReason)            # a click: no ring
        assert not button.ring_shown() and _ring_pixels(button)[0] == 0
        focus(home.folder_button, Qt.FocusReason.BacktabFocusReason)
        assert home.folder_button.ring_shown()
    finally:
        window.close()


def test_continue_watching_and_watched_are_apart(tmp_path, monkeypatch, show):
    root, episodes = show
    clock = iter(range(100, 200))
    library = Library(tmp_path / 'library.json', clock=lambda: next(clock))
    film = touch(tmp_path / 'Movies' / 'Film.mkv')
    finished = touch(tmp_path / 'Movies' / 'Old film.mkv')
    library.record(finished, 6000, 6000)             # watched
    library.record(film, 600, 6000)                  # half
    library.record(episodes['s1e2'], 3000, 3000)     # a show's episode, watched: its next one is found later
    window, fake = make_window(tmp_path, monkeypatch, library=library)
    home = window.home
    try:
        # The show's row leaves Watched as soon as its next episode is known (newest first again).
        assert wait_for(lambda: home.section_of(str(episodes['s3e1'])) == 'continue')
        assert [e.path for e in home.entries] == [str(episodes['s3e1']), str(film), str(finished)]
        assert home.list.row(home.heading) == 2 and home.list.item(3).data(Qt.ItemDataRole.UserRole) == str(finished)
        assert home.list.itemWidget(home.list.item(0)).remaining.text() == 'Next episode'
        assert not home.heading.flags() & Qt.ItemFlag.ItemIsSelectable
        # Delete on a Watched row: the next row (or the one before) takes its place.
        home.list.setCurrentRow(3)
        QTest.keyClick(home.list, K.Key_Delete)
        assert wait_for(lambda: [e.path for e in home.entries] == [str(episodes['s3e1']), str(film)])
        assert home.heading is None
        assert home.recent_title.text() == 'Continue watching'
    finally:
        window.close()


def test_remove_from_the_list_offers_undo_for_a_while(tmp_path, monkeypatch, show):
    """Delete names the row in a notice at the page's foot with Undo (Ctrl+Z): the entries come back
    as they were, the row selected where it was; a show's row brings all its episodes back; the
    offer lapses after UNDO_MS, and a message then still shows on its own."""
    root, episodes = show
    clock = iter(range(100, 200))
    library = Library(tmp_path / 'library.json', clock=lambda: next(clock))
    film = touch(tmp_path / 'Movies' / 'Film.mkv')
    other = touch(tmp_path / 'Movies' / 'Other.mkv')
    library.record(other, 900, 6000, aid=2)
    library.record(film, 600, 6000)
    library.record(episodes['s1e1'], 300, 3000)
    library.record(episodes['s1e2'], 400, 3000)
    window, fake = make_window(tmp_path, monkeypatch, library=library)
    home = window.home
    try:
        window.resize(900, 700)
        assert [e.path for e in home.entries] == [str(episodes['s1e2']), str(film), str(other)]
        assert not window.undo_offered() and window.key_action(K.Key_Z, Qt.KeyboardModifier.ControlModifier) is None
        home.list.setCurrentRow(2)
        QTest.keyClick(home.list, K.Key_Delete)
        assert [e.path for e in home.entries] == [str(episodes['s1e2']), str(film)] and not library.knows(other)
        assert not home.undo_bar.isHidden() and home.undo_text.text() == 'Removed from the list: Other.mkv'
        assert home.undo_button.toolTip() == 'Undo (Ctrl+Z)'
        assert home.undo_button.focusPolicy() == Qt.FocusPolicy.NoFocus
        bar = home.undo_bar.geometry()
        assert bar.bottom() <= home.height() - 24 and home.rect().contains(bar)
        # A lower page: the notice moves with its foot. (Never shown: the resize event is sent.)
        size = home.size()
        resize(home, QSize(size.width(), size.height() - 80))
        moved = home.undo_bar.geometry()
        assert moved.bottom() <= home.height() - 24 and home.rect().contains(moved) and moved.top() < bar.top()
        resize(home, size)
        assert home.undo_bar.geometry() == bar
        # A message meanwhile sits above the notice.
        window.show_text('Something else', 2000)
        assert home.message.geometry().bottom() < bar.top()
        # Ctrl+Z (the key in effect): back as it was, selected where it was.
        window.key_action(K.Key_Z, Qt.KeyboardModifier.ControlModifier)()
        assert [e.path for e in home.entries] == [str(episodes['s1e2']), str(film), str(other)]
        assert library.entry(other).position == 900 and library.entry(other).aid == 2
        assert home.list.currentRow() == 2 and home.undo_bar.isHidden() and not window.undo_offered()
        assert window.key_action(K.Key_Z, Qt.KeyboardModifier.ControlModifier) is None
        # A show's row: every episode goes, and the button brings every one back.
        home.list.setCurrentRow(0)
        QTest.keyClick(home.list, K.Key_Delete)
        assert not library.knows(episodes['s1e1']) and not library.knows(episodes['s1e2'])
        assert home.undo_text.text() == 'Removed from the list: ' + episodes['s1e2'].name
        home.undo_button.click()
        assert library.entry(episodes['s1e1']).position == 300 and library.entry(episodes['s1e2']).position == 400
        assert home.entries[0].path == str(episodes['s1e2']) and home.list.currentRow() == 0
        # The offer lapses: nothing to put back, the notice goes.
        home.list.setCurrentRow(1)
        QTest.keyClick(home.list, K.Key_Delete)
        assert home.undo_timer.isActive() and home.undo_timer.interval() == home.UNDO_MS
        home.undo_timer.timeout.emit()
        assert home.undo_bar.isHidden() and not home.undo_offered() and not home.undo_remove()
        assert not library.knows(film)
        # Clear viewing history: nothing to put back into it.
        home.list.setCurrentRow(0)
        QTest.keyClick(home.list, K.Key_Delete)
        assert home.undo_offered()
        home.clear()
        assert not home.undo_offered() and home.undo_bar.isHidden()
    finally:
        window.close()


def test_undo_selects_a_shows_row_by_its_episodes(tmp_path, monkeypatch, show):
    """A show's row that offers its next episode, removed and put back, is selected again: the row
    comes back under its watched episode and moves to the next one, the selection with it."""
    root, episodes = show
    clock = iter(range(100, 200))
    library = Library(tmp_path / 'library.json', clock=lambda: next(clock))
    a = touch(tmp_path / 'Movies' / 'A.mkv')
    c = touch(tmp_path / 'Movies' / 'C.mkv')
    library.record(a, 600, 6000)
    library.record(episodes['s1e2'], 3000, 3000)    # watched: its next episode is looked up
    library.record(c, 600, 6000)
    window, fake = make_window(tmp_path, monkeypatch, library=library)
    home = window.home
    try:
        following = str(episodes['s3e1'])
        assert wait_for(lambda: home.section_of(following) == 'continue')
        home.list.setCurrentRow(home.list_row([e.path for e in home.entries].index(following)))
        QTest.keyClick(home.list, K.Key_Delete)
        assert following not in [e.path for e in home.entries]
        assert home.undo_remove()
        assert wait_for(lambda: home.section_of(following) == 'continue')
        assert home.list.current_path() == following
    finally:
        window.close()


def test_undo_finds_a_shows_row_whose_newer_episode_was_played_meanwhile(tmp_path, monkeypatch, show):
    """While the notice shows, another episode of the removed show is played: the row is the show's
    under that newer entry, and Undo selects it by the removed episode among its files."""
    root, episodes = show
    clock = iter(range(100, 200))
    library = Library(tmp_path / 'library.json', clock=lambda: next(clock))
    a = touch(tmp_path / 'Movies' / 'A.mkv')
    c = touch(tmp_path / 'Movies' / 'C.mkv')
    library.record(a, 600, 6000)
    library.record(episodes['s1e2'], 600, 3000)
    library.record(c, 600, 6000)
    window, fake = make_window(tmp_path, monkeypatch, library=library)
    home = window.home
    try:
        removed, newer = str(episodes['s1e2']), str(episodes['s3e1'])
        home.list.setCurrentRow(home.list_row([e.path for e in home.entries].index(removed)))
        QTest.keyClick(home.list, K.Key_Delete)
        library.record(newer, 600, 3000)
        assert home.undo_remove()
        paths = [e.path for e in home.entries]
        assert newer in paths and removed not in paths       # one row for the show, under the newer entry
        assert home.list.current_path() == newer
    finally:
        window.close()


def test_ctrl_z_puts_back_what_the_open_playlist_page_removed_first(tmp_path, monkeypatch, media):
    """The Playlist page lies over the home page: Ctrl+Z puts its Remove back first, and the home
    page's notice waits behind it; with the menu closed Ctrl+Z reaches the home page's."""
    from luxacris import local_queue
    from test_playlist_controls import load, row, settle
    folder, files = media
    library = Library(tmp_path / 'library.json')
    film = touch(tmp_path / 'Movies' / 'Film.mkv')
    library.record(film, 600, 6000)
    window, fake = make_window(tmp_path, monkeypatch, library=library)
    queue = local_queue.queue_of(window)
    menu = window.settings_menu
    ctrl_z = lambda: window.key_action(K.Key_Z, Qt.KeyboardModifier.ControlModifier)()     # noqa: E731
    try:
        window.open_path(files['Ep 1.mkv'])
        settle(window)
        load(window, fake, files['Ep 1.mkv'], open=False)
        window.close_file()
        settle(window)
        assert window.home_visible()
        home = window.home
        home.list.setCurrentRow(home.list_row([e.path for e in home.entries].index(str(film))))
        QTest.keyClick(home.list, K.Key_Delete)
        assert home.undo_offered() and not library.knows(film)
        menu.open_block('queue')
        target = row(menu, 'Ep 2.mkv')
        target.setFocus()
        QTest.keyClick(target, K.Key_Delete)
        assert str(files['Ep 2.mkv']) not in queue.queue.items
        ctrl_z()
        assert str(files['Ep 2.mkv']) in queue.queue.items
        assert home.undo_offered() and not library.knows(film)
        menu.hide()
        ctrl_z()
        assert library.knows(film) and not home.undo_offered()
    finally:
        window.close()


def test_the_notice_cuts_a_long_name_in_the_middle(tmp_path, monkeypatch):
    library = Library(tmp_path / 'library.json')
    long_name = 'A very long film name that goes on and on ' * 2 + 'The End.mkv'
    film = touch(tmp_path / 'Movies' / long_name)
    other = touch(tmp_path / 'Movies' / 'Other.mkv')
    library.record(other, 600, 6000)
    library.record(film, 600, 6000)
    window, fake = make_window(tmp_path, monkeypatch, library=library)
    home = window.home
    try:
        home.list.setCurrentRow(home.list_row([e.path for e in home.entries].index(str(film))))
        QTest.keyClick(home.list, K.Key_Delete)
        full = f'Removed from the list: {long_name}'
        shown = home.undo_text.text()
        assert shown != full and '\u2026' in shown and shown.startswith('Removed from the list: A very')
        assert shown.endswith('The End.mkv') and home.undo_text.toolTip() == full
        # It fits beside Undo in the bar (the bar's margins 16 and 6, its spacing 12).
        room = home.undo_bar.width() - 16 - 6 - 12 - home.undo_button.sizeHint().width()
        assert home.undo_text.fontMetrics().horizontalAdvance(shown) <= room
        # A narrower page, a narrower bar: less of the name.
        size = home.size()
        resize(home, QSize(size.width() - 200, size.height()))
        assert len(home.undo_text.text()) < len(shown)
        resize(home, size)
        assert home.undo_text.text() == shown
    finally:
        window.close()


def test_the_notice_keeps_the_episode_code_of_a_long_name(tmp_path, monkeypatch):
    library = Library(tmp_path / 'library.json')
    long_name = 'The.Very.Long.Show.Name.S02E03.Episode.Title.2160p.UHD.BluRay.REMUX.HDR10.HEVC-SOMEGROUP.mkv'
    episode = touch(tmp_path / 'TV' / long_name)
    other = touch(tmp_path / 'Movies' / 'Other.mkv')
    library.record(other, 600, 6000)
    library.record(episode, 600, 6000)
    window, fake = make_window(tmp_path, monkeypatch, library=library)
    home = window.home
    try:
        home.list.setCurrentRow(home.list_row([e.path for e in home.entries].index(str(episode))))
        QTest.keyClick(home.list, K.Key_Delete)
        size = home.size()
        for width in (size.width(), size.width() - 200):
            resize(home, QSize(width, size.height()))
            shown = home.undo_text.text()
            assert shown.startswith('Removed from the list: The.') and 'S02E03' in shown, width
            assert shown.endswith('\u2026') and shown != home.undo_text.toolTip(), width
    finally:
        window.close()


def test_the_list_shows_the_focus_ring_on_its_current_row(tmp_path, monkeypatch, media):
    folder, files = media
    library = Library(tmp_path / 'library.json')
    library.record(files['Ep 1.mkv'], 600, 3000)
    window, fake = make_window(tmp_path, monkeypatch, library=library)
    home = window.home
    try:
        window.show()
        QTest.qWait(30)
        focus(home.list, Qt.FocusReason.TabFocusReason)
        rect = home.list.visualItemRect(home.list.item(0))
        image = home.list.viewport().grab().toImage()
        ratio = image.devicePixelRatio()
        top = int((rect.top() + 3) * ratio)              # the row's 2 px margin, then the ring
        xs = range(int((rect.left() + 12) * ratio), int((rect.right() - 12) * ratio))
        row = [QColor(image.pixel(x, top)).rgb() for x in xs]
        assert row.count(WHITE) > len(row) // 2
        focus(home.list, Qt.FocusReason.TabFocusReason, QEvent.Type.FocusOut)
        image = home.list.viewport().grab().toImage()
        assert [QColor(image.pixel(x, top)).rgb() for x in xs].count(WHITE) == 0
    finally:
        window.close()


def test_keyboard_focus_on_a_list_without_a_current_row_lands_on_a_row(tmp_path, monkeypatch, media):
    folder, files = media
    library = Library(tmp_path / 'library.json')
    library.record(files['Ep 2.mkv'], 3000, 3000)
    library.record(files['Ep 1.mkv'], 600, 3000)
    window, fake = make_window(tmp_path, monkeypatch, library=library)
    home = window.home
    try:
        window.show()
        QTest.qWait(30)
        home.list.setCurrentRow(1)                       # the heading
        focus(home.list, Qt.FocusReason.TabFocusReason)
        assert home.list.currentRow() == 0 and home.list.mapToGlobal(QPoint()).x() < 0   # still off-screen
    finally:
        window.close()


def test_one_double_click_opens_once_after_many_row_changes(tmp_path, monkeypatch, media):
    """The double-click is connected once (RecentList.__init__), not on every row change."""
    folder, files = media
    library = Library(tmp_path / 'library.json')
    library.record(files['Ep 2.mkv'], 3000, 3000)        # Watched
    library.record(files['Ep 1.mkv'], 600, 3000)         # Continue watching
    window, fake = make_window(tmp_path, monkeypatch, library=library)
    home = window.home
    opened = []
    home.list.openRequested.disconnect()
    home.list.openRequested.connect(opened.append)
    try:
        for row in (0, 2, 0, 2, 0, 2):
            home.list.setCurrentRow(row)
        home.list.itemDoubleClicked.emit(home.list.item(0))
        assert opened == [str(files['Ep 1.mkv'])]
        home.list.itemDoubleClicked.emit(home.list.item(1))   # the Watched heading: nothing
        assert opened == [str(files['Ep 1.mkv'])]
    finally:
        window.close()


# ---------------------------------------------------------------- the first-run tour


def test_the_first_run_tour_walks_its_cards_and_goes_for_good(tmp_path, monkeypatch):
    from luxacris import home_tour
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        tour = window.home.tour
        assert tour is not None and tour.isVisibleTo(window.home)
        seen = []
        for _ in home_tour.STEPS:
            seen.append((tour.title.text(), tour.text.text(), tour.count.text(), tour.back.isVisibleTo(tour),
                         tour.hide_button.isVisibleTo(tour), tour.next.text()))
            if tour.index < len(home_tour.STEPS) - 1:
                tour.next.click()
        assert [s[0] for s in seen] == ['Open a video', 'The menus', 'The picture', 'What is playing, and how',
                                        'Help']
        assert [s[2] for s in seen] == [f'{i} of 5' for i in range(1, 6)]
        assert tour.count.font().featureValue(QFont.Tag('tnum')) == 1     # its digits hold their width
        assert [s[3] for s in seen] == [False, True, True, True, True]          # no Back on the first card
        assert [s[4] for s in seen] == [True, True, True, True, False]          # Done ends it on the last
        assert [s[5] for s in seen] == ['Next'] * 4 + ['Done']
        # the keys in effect (local_keys' defaults here)
        assert 'Compare original (B) shows the original' in seen[2][1]
        assert seen[3][1].startswith('Playback info (I) shows')
        assert seen[4][1].startswith('The User guide (F1), also in the right-click menu')
        tour.back.click()
        assert tour.index == 3
        tour.next.click()
        tour.next.click()                                                       # Done
        assert window.home.tour is None and window.settings.value(home_tour.DONE_SETTING) in (True, 'true')
        window.settings.sync()
    finally:
        window.close()
    again, fake = make_window(tmp_path, monkeypatch)                            # the same settings: no tour
    try:
        assert again.home.tour is None
    finally:
        again.close()


def test_hide_the_tour_puts_it_away_and_the_keyboard_stays_on_the_page(tmp_path, monkeypatch):
    from luxacris import home_tour
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        tour = window.home.tour
        tour.next.click()
        tour.back.setFocus(Qt.FocusReason.TabFocusReason)
        tour.back.click()                                                       # Back goes: Next has the keyboard
        assert tour.index == 0 and not tour.back.isVisibleTo(tour)
        assert window.focusWidget() is tour.next                                # (the window's focus child)
        tour.hide_button.setFocus(Qt.FocusReason.TabFocusReason)
        tour.hide_button.click()
        assert window.home.tour is None and home_tour.done(window.settings)
        assert window.focusWidget() is window.home.open_button                  # nothing listed yet: Open file…
    finally:
        window.close()


def test_done_by_keyboard_leaves_the_keyboard_on_the_page(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        tour = window.home.tour
        tour.show_step(4)
        tour.next.setFocus(Qt.FocusReason.TabFocusReason)
        focus(tour.next, Qt.FocusReason.TabFocusReason)
        tour.next.click()                                                       # Done
        assert window.home.tour is None and window.focusWidget() is window.home.open_button
    finally:
        window.close()


def test_the_tour_waits_in_a_small_window_and_is_never_squeezed(tmp_path, monkeypatch):
    from PySide6.QtCore import QSize
    from PySide6.QtGui import QResizeEvent
    from luxacris import home_tour
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        home = window.home
        for size, shown in ((QSize(640, 380), False), (QSize(640, 420), False), (QSize(900, 560), True),
                            (QSize(1280, 800), True)):
            home.resize(size)
            QApplication.sendEvent(home, QResizeEvent(size, QSize()))
            assert home.tour.isVisibleTo(home) == shown, size
            if shown:
                width = home.column.parentWidget().width()
                needed = []
                for index in range(5):
                    home.tour.show_step(index)
                    needed.append(home.tour.layout().totalHeightForWidth(width))
                home.tour.show_step(0)
                assert home.tour.maximumHeight() == home.tour.minimumHeight() == max(needed) > 60
        assert not home_tour.done(window.settings)                             # waiting, not put away
    finally:
        window.close()


def test_the_tour_names_the_keys_in_effect_and_none_without_a_key(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        tour = window.home.tour
        tour.show_step(3)
        for combo in list(window.keymap.bound['info']):
            window.keymap.remove('info', combo)
        window.keys_changed()
        assert tour.text.text().startswith('Playback info shows the file')
    finally:
        window.close()


def test_clear_viewing_history_when_only_youtube_has_a_position(tmp_path, monkeypatch):
    window, _ = make_window(tmp_path, monkeypatch)
    try:
        window.library.record_youtube('Ab3_dE5-gH7', 93, 600)
        assert not window.home.entries
        menu = window.home.context_menu()
        clear = next(action for action in menu.actions() if action.text() == 'Clear viewing history…')
        monkeypatch.setattr(window.home, 'confirm_clear', lambda: True)
        clear.trigger()
        assert not window.library.youtube_position('Ab3_dE5-gH7')
        assert 'Clear viewing history…' not in [a.text() for a in window.home.context_menu().actions()]
    finally:
        window.close()
