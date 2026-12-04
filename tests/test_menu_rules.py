# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The local player's menus: one icon rule per page, the captions button apart from
the Subtitles button, pages titled as the rows that open them, the cue for rows below the sheet's
edge, and switches that keep their chosen value while off (local-player-menus.md "Icons" and
"Switches with a value"; design-code 5 and 9)."""
import pytest
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPushButton

from luxacris import design_tokens as T
from luxacris import local_ui
from luxacris.player_ui import FoldCue, MenuRow, picture_rows
from test_local_player import AUDIO, CHAPTERS, load, make_window, media, no_display_probe, qapp  # noqa: F401
from test_player_layout import any_size, place  # noqa: F401  (any_size: place() sizes past a small screen)


def rows(menu):
    """The open page's rows below its back row, top to bottom (the pinned ones last)."""
    found = [b for b in menu.page_widgets(QPushButton) if isinstance(b, MenuRow) and not b.property('back')]
    return found


def mark_shown(row):
    """Whether the row's icon column shows anything (a glyph or the tick)."""
    mark = row.layout().itemAt(0).widget()
    pixmap = mark.pixmap()
    return pixmap is not None and not pixmap.isNull()


def every_page(menu):
    pages = sorted(set(menu.TITLES) | set(menu.PARENTS))
    return [page for page in pages if page not in ('main', 'speed', 'subtitle_more', 'quality')]


@pytest.fixture
def loaded(tmp_path, monkeypatch, media):
    """A local player with a file playing: tracks, chapters, a playlist of three videos."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    load(window, fake, files['Ep 1.mkv'], chapters=CHAPTERS)
    window.settings_menu.show()
    yield window
    window.settings_menu.hide()
    window.close()


def test_each_page_follows_one_icon_rule(loaded):
    menu = loaded.settings_menu
    seen = {}
    for page in [*every_page(menu), 'queue']:
        menu.options(page)
        if menu.page != page:
            continue
        rule = local_ui.icon_rule(page)
        seen[rule] = seen.get(rule, 0) + 1
        for row in rows(menu):
            glyph, ticked = row.property('glyph'), bool(row.property('marked'))
            title = row.property('title')
            if rule == 'all':
                assert glyph and mark_shown(row), (page, title)
            elif rule == 'none':
                assert not glyph and not ticked and not mark_shown(row), (page, title)
            else:   # 'choices': only the choice in effect shows a mark, its tick
                assert not glyph, (page, title)
                assert mark_shown(row) == ticked, (page, title)
    assert seen['all'] >= 7 and seen['none'] >= 4 and seen['choices'] >= 30
    # The rules as documented: the blocks but Post-processing, the block list, the playlist and
    # Size and position have a glyph on every row; Post-processing none.
    assert [local_ui.icon_rule(page) for page in ('audio', 'subtitles', 'queue', 'video', 'display', 'blocks',
                                                   'sub_style', 'queue:Season 1', 'post', 'denoise', 'view')] == \
        ['all'] * 8 + ['none', 'choices', 'choices']


def test_the_playlist_marks_the_video_playing_with_the_play_glyph(loaded):
    menu = loaded.settings_menu
    menu.options('queue')
    videos = [row for row in rows(menu) if row.property('title') and row.property('title').startswith('Ep ')]
    assert [row.property('glyph') for row in videos] == ['play', 'file-video-outline', 'file-video-outline']
    assert [bool(row.property('marked')) for row in videos] == [True, False, False]


def test_closed_caption_is_the_captions_button_alone(loaded):
    """CC (C) turns the subtitles on or off; the Subtitles button opens the menu. They are named
    apart, and closed-caption is the captions button's glyph only: no menu row uses it."""
    window, menu = loaded, loaded.settings_menu
    subtitles = window.menu_block_buttons['subtitles']
    assert window.cc.toolTip() == window.cc.accessibleName() == window.key_tip('Subtitles on/off', 'captions')
    assert window.cc.toolTip().startswith('Subtitles on/off (')
    assert subtitles.toolTip() == subtitles.accessibleName() == 'Subtitles'
    for page in [*every_page(menu), 'queue', 'blocks']:
        menu.options(page)
        for row in rows(menu):
            assert not (row.property('glyph') or '').startswith('closed-caption'), (page, row.property('title'))
    # The Subtitles block's Track row has the block's glyph, as Audio's Track row has Audio's.
    menu.options('subtitles')
    track = next(row for row in rows(menu) if row.property('title') == 'Track')
    assert track.property('glyph') == 'subtitles-outline'
    menu.options('audio')
    assert next(row for row in rows(menu) if row.property('title') == 'Track').property('glyph') == 'music-note-outline'
    # The captions button never opens the menu.
    menu.hide()
    window.cc.click()
    assert not menu.isVisible()


def test_a_page_is_titled_as_the_row_that_opens_it(loaded):
    """The back row of every page says what the row that opened it says (Keep receiver
    awake and Size and position among them)."""
    menu = loaded.settings_menu
    checked = 0
    for page in [*every_page(menu), 'queue', 'blocks']:
        menu.options(page)
        if menu.page != page:
            continue
        for title in [row.property('title') for row in rows(menu) if row.property('submenu')]:
            menu.options(page)
            row = next(r for r in rows(menu) if r.property('title') == title)
            row.click()
            if menu.page in (page, None) or not menu.isVisible():
                menu.show()
                continue
            assert menu.TITLES[menu.page] == title, (page, title, menu.page)
            checked += 1
    assert checked >= 40


def test_a_page_below_the_sheets_edge_shows_a_cue_that_follows_the_keyboard(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.stack.setCurrentWidget(window.video)
        place(window, 1280, 720)
        menu = window.settings_menu
        menu.show()
        menu.open_block('subtitles')      # fits: no cue
        qapp().processEvents()
        cue = menu.fold_cue
        assert menu.scroll.verticalScrollBar().maximum() == 0 and not cue.isVisible()
        menu.open_block('audio')          # longer than a 720 px picture's sheet
        qapp().processEvents()
        bar = menu.scroll.verticalScrollBar()
        assert bar.maximum() > 0 and bar.value() == 0 and cue.isVisible()
        view = menu.scroll.viewport().geometry()
        assert cue.geometry() == QRect(view.left(), view.bottom() + 1 - cue.height(), view.width(), cue.height())
        assert cue.height() == round(FoldCue.HEIGHT * menu.k) and cue.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        # the rows and the inline controls' stops (Maximum volume's slider)
        stops = [b for b in menu.focus_stops() if b.isEnabled() and not b.property('noStop')]
        # Down through the page: the focused row is always clear of the cue; at the end the cue goes.
        menu.focus_row(0)
        for _ in range(len(stops) - 1):
            menu.focus_row(1)
            qapp().processEvents()
            focused = menu.focusWidget()
            top = focused.mapTo(menu.scroll, focused.rect().topLeft())
            row = QRect(top, focused.size())
            if cue.isVisible():
                assert not row.intersects(cue.geometry()), focused.property('title')
        assert menu.focusWidget() is stops[-1]
        assert bar.value() == bar.maximum() and not cue.isVisible()
        menu.focus_row(1)                 # Down from the last row: the first, and the cue is back
        qapp().processEvents()
        assert menu.focusWidget() is stops[0] and bar.value() == 0 and cue.isVisible()
        # Tab walks the rows too (Qt's focus chain through the scroll area), also clear of the cue.
        for _ in range(len(stops) - 1):
            QTest.keyClick(menu.focusWidget(), Qt.Key.Key_Tab)
            focused = menu.focusWidget()
            row = QRect(focused.mapTo(menu.scroll, focused.rect().topLeft()), focused.size())
            if cue.isVisible():
                assert not row.intersects(cue.geometry()), focused.property('title')
        assert bar.value() > 0
        # The wheel and the scroll bar move it too.
        bar.setValue(bar.maximum())
        assert not cue.isVisible()
        bar.setValue(bar.maximum() - 1)
        assert cue.isVisible()
        # Drawn: the sheet's surface at its foot, the chevron in the middle of it.
        image = cue.grab().toImage()
        ratio = image.devicePixelRatio()
        assert image.pixelColor(2, image.height() - 2).name() == QColor(T.SURFACE_RAISED).name()
        glyph = [image.pixelColor(round(image.width() / 2 + dx * ratio), image.height() - round(dy * ratio))
                 for dx in range(-8, 8) for dy in range(1, 16)]
        assert any(c.lightness() > QColor(T.SURFACE_RAISED).lightness() + 60 for c in glyph)
        menu.hide()
    finally:
        window.close()



SWITCHES = (('Noise reduction', 'denoise', 'Denoise · removes grain', 'denoise'),
            ('Artifact removal', 'artifacts', 'Restore · compressed video', 'rca'),
            ('Debanding', 'deband', 'Deband · compressed video', 'pmp'),
            ('Sharpening', 'sharpen', 'High', 'sharpen'))


def test_motion_s_switch_keeps_its_mode_ticked_and_runs_nothing(tmp_path, monkeypatch, media):
    """Motion's switch is its Off: off keeps the mode last in effect ticked, says what turning it on runs and
    loads no Motion shader; on puts the mode back; made the defaults, a relaunch keeps both."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'])
        window._event({'event': 'property-change', 'name': 'video-params',
                       'data': {'w': 1920, 'h': 1080, 'dw': 1920, 'dh': 1080, 'pixelformat': 'yuv420p',
                                'gamma': 'bt.1886', 'primaries': 'bt.709'}})
        window.set_picture(next(r for r in picture_rows(window, 'motion') if r.get('title') == 'Partial')['change'])
        post = {r['title']: r for r in picture_rows(window, 'post') if r.get('title')}
        assert (post['Motion']['kind'], post['Motion']['checked'], post['Motion']['page']) == ('toggle', True, 'motion')
        window.set_picture(post['Motion']['change'])            # off
        assert window.motion.currentText() == 'Off' and not window.motion_running
        post = {r['title']: r for r in picture_rows(window, 'post') if r.get('title')}
        assert not post['Motion']['checked'] and post['Motion']['change'] == {'motion': 'Partial'}
        rows_off = picture_rows(window, 'motion')
        assert [r['title'] for r in rows_off if r['kind'] == 'choice' and r['checked']] == ['Partial']
        assert {'kind': 'section', 'text': 'Off: nothing runs. Turned on, it uses Partial.'} in rows_off
        assert 'motion' not in window.active_shaders
        menu = window.settings_menu
        menu.show()
        menu.options('motion')
        assert [row.property('title') for row in rows(menu) if row.property('marked')] == ['Partial']
        menu.hide()
        window.set_picture(post['Motion']['change'])            # on again: the same mode
        assert window.motion.currentText() == 'Partial'
        window.set_picture({'motion': 'Off'})
        from luxacris import local_film
        local_film.feature_of(window).save_to_preset()
        settings = window.settings
    finally:
        window.close()
    from luxacris.local_app import LocalPlayerWindow
    from luxacris.local_library import Library
    again = LocalPlayerWindow(settings=settings, library=Library(tmp_path / 'library2.json'))
    try:
        assert again.motion.currentText() == 'Off'
        rows_again = picture_rows(again, 'motion')            # before any video: the kept line too
        assert [r['title'] for r in rows_again if r['kind'] == 'choice' and r['checked']] == ['Partial']
        assert {'kind': 'section', 'text': 'Off: nothing runs. Turned on, it uses Partial.'} in rows_again
    finally:
        again.close()


@pytest.mark.parametrize('title, page, choice, stage', SWITCHES)
def test_an_off_switch_keeps_its_chosen_value_and_runs_nothing(title, page, choice, stage, tmp_path, monkeypatch, media):
    """Off keeps the choice ticked on its page and runs nothing; on brings it back; made the
    defaults (Use for every video), a relaunch keeps both the switch and the choice (off means off: no shader of that stage loads)."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'])
        window._event({'event': 'property-change', 'name': 'video-params',
                       'data': {'w': 1920, 'h': 1080, 'dw': 1920, 'dh': 1080, 'pixelformat': 'yuv420p',
                                'gamma': 'bt.1886', 'primaries': 'bt.709'}})
        pick = next(r for r in picture_rows(window, page) if r.get('title') == choice)
        window.set_picture(pick['change'])
        post = {r['title']: r for r in picture_rows(window, 'post') if r.get('title')}
        assert post[title]['checked']
        window.set_picture(post[title]['change'])            # off
        post = {r['title']: r for r in picture_rows(window, 'post') if r.get('title')}
        assert not post[title]['checked']
        rows_off = picture_rows(window, page)
        ticked = [r['title'] for r in rows_off if r['kind'] == 'choice' and r['checked']]
        assert ticked[:1] == [choice]
        uses = choice + (' · temporal' if page == 'denoise' and window.picture_state()['denoiseTemporal'] else '')
        assert rows_off[-1] == {'kind': 'section', 'text': f'Off: nothing runs. Turned on, it uses {uses}.'}
        assert stage not in window.active_shaders
        # The local menu shows the kept choice ticked under the off switch.
        menu = window.settings_menu
        menu.show()
        menu.options(page)
        marked = [row.property('title') for row in rows(menu) if row.property('marked')]
        assert marked[:1] == [choice]
        menu.hide()
        window.set_picture(post[title]['change'])            # on again: the same choice
        assert picture_rows(window, 'post')[[r.get('title') for r in picture_rows(window, 'post')].index(title)]['checked']
        assert [r['title'] for r in picture_rows(window, page) if r['kind'] == 'choice' and r['checked']][:1] == [choice]
        window.set_picture({post[title]['change'] and next(iter(post[title]['change'])): False})   # off, and closed
        assert not window.picture_state()[page]
        # Changed during a video, they are its own (local_film); made the defaults, a relaunch keeps them.
        from luxacris import local_film
        local_film.feature_of(window).save_to_preset()
        settings = window.settings
    finally:
        window.close()
    from luxacris.local_app import LocalPlayerWindow
    from luxacris.local_library import Library
    again = LocalPlayerWindow(settings=settings, library=Library(tmp_path / 'library2.json'))
    try:
        rows_again = picture_rows(again, page)
        post = {r['title']: r for r in picture_rows(again, 'post') if r.get('title')}
        assert not post[title]['checked']
        assert [r['title'] for r in rows_again if r['kind'] == 'choice' and r['checked']][:1] == [choice]
    finally:
        again.close()
