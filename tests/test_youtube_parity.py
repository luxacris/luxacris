# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The YouTube player against the local player: the Post-processing and
Subtitle delay pages have one definition (player_ui.picture_rows, subtitle_delay_rows) that both
Qt gear menus render and the browser's in-page menu receives. A row that one renderer shows and
another does not fails here or in tests/extension.test.cjs (which renders
tests/fixtures/menu_pages.json)."""
import json
import os
import re
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from luxacris import display_menu, preset_menu, subtitle_size, subtitle_text
from step_sliders import slider_names
from luxacris.browser_protocol import validate, validate_picture
from luxacris.display_menu import DISPLAY_PAGES
from luxacris.player_ui import (MENU_PAGES, PICTURE_PAGES, PIPELINE_PAGES, SUBTITLE_DELAY_NOTE, ElideLabel, MenuRow,
                             menu_page, menu_pages, picture_rows, subtitle_delay_rows)
from isolation import require_isolated

FIXTURE = Path(__file__).parent / 'fixtures' / 'menu_pages.json'


def make_youtube(tmp_path, monkeypatch, name='player'):
    require_isolated('test_youtube_parity.make_youtube')
    from luxacris import display_probe
    from luxacris.app import PlayerWindow
    from luxacris.backend import MpvBackend
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(MpvBackend, 'start', lambda *_: None)
    monkeypatch.setattr(display_probe, 'display_info', lambda target=None: None)
    window = PlayerWindow(settings=QSettings(str(tmp_path / f'{name}.ini'), QSettings.Format.IniFormat))
    monkeypatch.setattr(window.backend, 'set', lambda key, value: None)
    monkeypatch.setattr(window.backend, 'command', lambda *args: None)
    return window


def make_local(tmp_path, monkeypatch):
    require_isolated('test_youtube_parity.make_local')
    from luxacris.backend import MpvBackend
    from luxacris.local_app import LocalPlayerWindow
    from luxacris.local_library import Library
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(MpvBackend, 'start', lambda *a, **k: None)
    window = LocalPlayerWindow(settings=QSettings(str(tmp_path / 'local.ini'), QSettings.Format.IniFormat),
                               library=Library(tmp_path / 'library.json'))
    monkeypatch.setattr(window.backend, 'set', lambda key, value: None)
    monkeypatch.setattr(window.backend, 'command', lambda *args: None)
    return window


@pytest.fixture(params=['youtube', 'local'])
def window(request, tmp_path, monkeypatch):
    win = make_youtube(tmp_path, monkeypatch) if request.param == 'youtube' else make_local(tmp_path, monkeypatch)
    yield win
    win.settings_menu.hide()
    win.close()


def rendered(menu):
    """(titles of the rows, texts of the section lines) of the open Qt page, back row excluded."""
    titles = [b.property('title') for b in menu.body.findChildren(QPushButton) if b.property('title')][1:]
    texts = [label.text() for label in menu.body.findChildren(QLabel) if label.text() and label.parent() is menu.body]
    return titles, texts


def rendered_rows(menu):
    """Each row of the open Qt page as (title, value, tooltip, checked), back row excluded:
    checked is a switch's state or a radio row's check mark."""
    rows = []
    for button in [b for b in menu.page_widgets(MenuRow) if b.property('title')][1:]:
        labels = [label.full_text for label in button.findChildren(ElideLabel)]
        checked = button.isChecked() if button.isCheckable() else button.property('marked')
        rows.append((labels[0], labels[1] if len(labels) > 1 else '', button.toolTip(), bool(checked)))
    return rows


def expected(rows):
    titles = [row['title'] for row in rows if row['kind'] not in ('section', 'note')]
    return titles, [row['text'] for row in rows if row['kind'] in ('section', 'note')]


def expected_rows(rows):
    return [(row['title'], row['value'] or '', row.get('tip', ''), bool(row.get('checked')))
            for row in rows if row['kind'] not in ('section', 'slider')]


def expected_sliders(rows):
    """The model's step sliders as 'title value' (step_sliders.slider_names)."""
    return [f"{row['title']} {row['value']}".strip() for row in rows if row['kind'] == 'slider']


@pytest.mark.parametrize('debander', ['Auto', 'mpv built-in'])
def test_the_qt_gear_menus_render_every_row_of_the_model(window, debander):
    """Every row with its value, tooltip and state, every section line and nothing else."""
    window.set_picture({'debander': debander, 'sharpen': True})
    window.compare.setChecked(True)
    menu = window.settings_menu
    for page in PICTURE_PAGES:
        menu.open_page(page)
        model = picture_rows(window, page)
        want = expected_rows(model)
        assert rendered_rows(menu) == want, page
        assert slider_names(menu) == expected_sliders(model), page
        assert rendered(menu)[1] == expected(model)[1], page
    assert ('Compare original', window.key_text('compare'), menu_tip('Compare original'), True) in \
        expected_rows(picture_rows(window, 'post'))
    window.compare.setChecked(False)
    menu.hide()


def menu_tip(title):
    from luxacris.player_ui import PICTURE_TIPS
    return PICTURE_TIPS[title]


LONG = ('Mitchell · stretched one way, so Downscale cannot run on this picture: the source is anamorphic '
        'and the output is wider than it is tall')


def long_lines(window, monkeypatch):
    """Every status line and the Rescale value as long as a real fallback reason gets."""
    original = window.picture_state

    def state():
        s = original()
        for key in ('scaling', 'tone', 'output', 'renderer', 'deinterlaceStatus', 'artifactStatus', 'debandStatus',
                    'chromaStatus', 'sharpenStatus', 'ditherStatus'):
            s[key] = f'{key}: Vulkan · hardware decoding failed (d3d11va: unsupported profile) · {LONG}'
        s['values'] = {**s['values'], 'rescale': LONG}
        return s
    monkeypatch.setattr(window, 'picture_state', state)


def test_long_status_lines_wrap_inside_the_menu(window, monkeypatch):
    """The menu cannot scroll sideways: a long line must wrap, not widen every row and cut
    off the switches and values on the right."""
    long_lines(window, monkeypatch)
    window.set_picture({'sharpen': True})
    menu = window.settings_menu
    for page in PICTURE_PAGES:
        menu.open_page(page)
        QApplication.processEvents()
        viewport = menu.scroll.viewport().width()
        assert menu.body.minimumSizeHint().width() <= viewport, page
        assert menu.body.width() <= viewport, page
    menu.hide()


def test_a_cut_off_value_shows_in_full_above_the_tooltip(window, monkeypatch):
    """Off means off: Rescale's value says why a step does not run, so hovering a row whose
    value is cut off shows the whole value, then the help text."""
    long_lines(window, monkeypatch)
    menu = window.settings_menu
    menu.open_page('post')
    QApplication.processEvents()
    row = next(b for b in menu.body.findChildren(MenuRow) if b.property('title') == 'Rescale')
    labels = row.findChildren(ElideLabel)
    # how they were laid out, and in which font, when none is cut
    assert any(label.elided() for label in labels), (menu.width(), [
        (label.width(), label.font().family(), label.font().pointSizeF(), label.font().pixelSize(),
         label.fontMetrics().horizontalAdvance(label.full_text), label.text()) for label in labels])
    assert row.hover_text() == f'Rescale · {LONG}\n\n{menu_tip("Rescale")}'
    short = next(b for b in menu.body.findChildren(MenuRow) if b.property('title') == 'Dithering')
    assert short.hover_text() == short.toolTip()      # nothing cut off: just the tooltip
    menu.hide()


def test_both_players_have_the_same_post_processing_rows(tmp_path, monkeypatch):
    youtube, local = make_youtube(tmp_path, monkeypatch), make_local(tmp_path, monkeypatch)
    try:
        for page in PICTURE_PAGES:
            assert expected(picture_rows(youtube, page))[0] == expected(picture_rows(local, page))[0], page
        post = expected(picture_rows(youtube, 'post'))[0]
        assert post == ['Preset', 'Deinterlacing', 'Noise reduction', 'Artifact removal', 'Debanding', 'Rescale',
                        'Brightness and colour', 'Motion',
                        'Sharpening', 'Dithering', 'Fit to this GPU', 'Your shaders',
                        'Compare original']
    finally:
        youtube.close()
        local.close()


def test_rows_carry_tooltips_and_every_change_is_allowlisted(window):
    for page, entry in menu_pages(window, (*PICTURE_PAGES, *PIPELINE_PAGES)).items():
        assert entry['parent'] in (*PICTURE_PAGES, *PIPELINE_PAGES, 'main') and entry['title']
        for row in entry['rows']:
            if row['kind'] in ('toggle', 'link', 'compare') and page == 'post':
                assert row['tip'], row['title']
            if 'change' in row:
                assert validate_picture(row['change']) == row['change'], (page, row)
            if row.get('page'):
                assert row['page'] in (*PICTURE_PAGES, *PIPELINE_PAGES, *preset_menu.PAGES)


def test_choosing_from_the_model_changes_the_setting_and_stays_where_the_row_says(window):
    menu = window.settings_menu
    menu.open_page('dither')
    rows = {b.property('title'): b for b in menu.body.findChildren(QPushButton) if b.property('title')}
    rows['Error diffusion'].click()
    assert window.dither.currentText() == 'Error diffusion' and menu.page == 'dither'
    menu.open_page('sharpen')
    rows = {b.property('title'): b for b in menu.body.findChildren(QPushButton) if b.property('title')}
    rows['High'].click()
    assert window.sharpener.currentText() == 'High' and menu.page == 'post'
    menu.hide()


def test_the_browser_status_carries_no_page_and_keeps_every_old_field(tmp_path, monkeypatch, shipped_display_defaults):
    """An older extension reads only the fields it knows (protocol 7 is unchanged). The status of
    the extension that names the page its menu shows carries no page's rows, whatever the pages
    hold: every page's revision, the rows that lead to the player's pages (menuRows) and the keys;
    the page named, alone (test_browser.py). So a row a later change adds to a page leaves the
    status as it is, but for that page's revision."""
    import os
    from luxacris import browser_bridge
    from luxacris.browser_bridge import BrowserBridge
    window = make_youtube(tmp_path, monkeypatch)
    bridge = None
    try:
        bridge = BrowserBridge(window, name=f'luxacris-parity-{os.getpid()}-{id(window)}')
        from test_overlay import Surface
        bridge.overlay.surface = Surface()
        bridge.overlay.attach()
        window.source = 'https://www.youtube.com/watch?v=aqz-KE-bpKQ'
        bridge.page_video = 'aqz-KE-bpKQ'  # as a page's hand-over of it, whose open records it
        state = bridge.handle({'action': 'status', 'page': None})
        assert state['protocol'] == 7
        for key in ('picture', 'pictureSummary', 'compare', 'quality', 'qualities', 'subtitle', 'subtitleMenu'):
            assert key in state
        assert state['subtitleDelay'] == 0
        assert not {'menu', 'menuRevision', 'pages'} & set(state) and set(state['pageRevisions']) == set(MENU_PAGES)
        # Each row as its page says it (its title and value): the main page and Subtitles show it before it opens,
        # Second subtitles only while a video is open; with them the Subtitles page's slider, Brightness in HDR.
        pages = menu_pages(window)
        assert state['menuRows'] == {**{page: {'title': pages[page]['title'], 'value': pages[page]['value']}
                                        for page in ('audio', 'display', 'sub_style', 'sub_text', 'sub_delay',
                                                     'sub_mode')},
                                     'sub_hdr': json.loads(json.dumps(display_menu.sub_white_slider(window)))}
        assert state['menuRows']['display']['value'] == window.display_status()[0]
        # A page that grows (a later row) does not reach the status: only its revision moves.
        real = browser_bridge.menu_pages
        monkeypatch.setattr(browser_bridge, 'menu_pages', lambda w: {**real(w), 'post': {'rows': ['x' * 60000]}})
        grown = bridge.handle({'action': 'status', 'page': None})
        assert grown.pop('pageRevisions').keys() == state.pop('pageRevisions').keys() and grown == state
        monkeypatch.setattr(browser_bridge, 'menu_pages', real)

        # The page the menu shows comes alone, with Auto's answer and the reason for this video.
        from test_motion import playing
        playing(window, hz=None, fps=23.976)
        window._frame_deinterlace(window._file_serial, False)
        window._event({'event': 'property-change', 'name': 'display-fps', 'data': 59.94})
        QApplication.processEvents()
        sent = bridge.handle({'action': 'status', 'page': 'post'})['pages']
        assert list(sent) == ['post']
        row = next(r for r in sent['post']['rows'] if r.get('title') == 'Motion')
        assert row['value'] == 'Auto · Remove judder'
        motion = bridge.handle({'action': 'status', 'page': 'motion'})['pages']['motion']
        assert {k: v for k, v in motion.items() if k != 'revision'} == json.loads(json.dumps(menu_page(window, 'motion')))
    finally:
        if bridge is not None:
            bridge.close()
        window.close()


def test_every_page_of_the_in_page_menu_comes_alone(tmp_path, monkeypatch):
    """Each page the in-page menu reaches is one the player gives on request (MENU_PAGES, the
    browser's allowlist): the pages older extensions get in 'menu' and the presets pages."""
    from luxacris.browser_protocol import shown_page, validate_page
    window = make_youtube(tmp_path, monkeypatch)
    try:
        pages = menu_pages(window)
        assert set(MENU_PAGES) == set(pages) == {*PICTURE_PAGES, *PIPELINE_PAGES, 'sub_second', 'sub_style', 'sub_text',
                                                 'sub_delay', 'sub_mode', *DISPLAY_PAGES,
                                                 *preset_menu.PAGES, 'audio', 'audio_track', 'night', 'device',
                                                 'delay', 'speed', 'view', 'aspect', 'shots'}
        for page in MENU_PAGES:
            model = menu_page(window, page)
            assert validate_page(page) == page and model['title'] and isinstance(model['rows'], list), page
            assert model == pages[page] and shown_page(page) == page, page
            for row in model['rows']:
                assert row.get('page') in (None, *MENU_PAGES), (page, row)
        with pytest.raises(ValueError):
            validate_page('subtitles')       # the extension's own page, asked for: refused
        assert [shown_page(page) for page in ('subtitles', 'chapters', ['post'])] == [None] * 3   # named: nothing
    finally:
        window.close()


def test_every_action_of_the_in_page_menu_goes_to_the_player(tmp_path, monkeypatch):
    """The in-page menu sends a row's change with its page's action ('picture' where the page names none:
    player-controls.js renderModel) or the row's own: the extension's worker forwards each to the player
    (shared.js, CONTROLS: one list for the page and the worker), and the player takes each of that list."""
    from luxacris.browser_protocol import validate
    shared = (Path(__file__).resolve().parents[1] / 'edge-extension' / 'shared.js').read_text(encoding='utf-8')
    listed = set(re.findall(r"'(\w+)'", re.search(r'CONTROLS: \[([^\]]*)\]', shared).group(1)))
    for action in listed:
        try:
            validate({'action': action, 'video': 'aqz-KE-bpKQ', 'value': None})
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            assert str(exc) != 'Unsupported browser action.', action
    window = make_youtube(tmp_path, monkeypatch)
    try:
        actions = {action for model in menu_pages(window).values()
                   for action in (model.get('action', 'picture'), *(row['action'] for row in model['rows']
                                                                    if 'action' in row))}
    finally:
        window.close()
    assert {'picture', 'display', 'preset', 'audio', 'speed', 'view', 'key'} <= actions
    assert actions <= listed, actions - listed


def fixture_menu(tmp_path, monkeypatch):
    """The model the extension test renders: the YouTube player with every optional line."""
    window = make_youtube(tmp_path, monkeypatch, 'fixture')
    try:
        from types import SimpleNamespace
        window.attached_overlay = SimpleNamespace(mode='attached', visible=True, close=lambda: None)
        window.set_picture({'debander': 'mpv built-in'})
        window.set_subtitle_delay(0.2, osd=False)
        # Motion's Pictures per second page, with a mode and a step greyed: Smooth for 23.976 fps on 120 Hz (as
        # the player knows it while the video plays; nothing is loaded), its 120 fps found too slow here
        window.display_fps, window.video_fps = 120.0, 23.976
        monkeypatch.setattr(window, 'video_params', {'w': 1920, 'h': 1080})
        monkeypatch.setattr(window, 'osd_dimensions', {'w': 1920, 'h': 1080, 'ml': 0, 'mr': 0, 'mt': 0, 'mb': 0})
        window.motion.setCurrentText('Smooth')
        window.motion_slow = (1920, 1080, 'smooth', 120.0, 120.0)
        window.apply_picture()
        return json.loads(json.dumps(menu_pages(window, [p for p in MENU_PAGES if p not in preset_menu.PAGES])))
    finally:
        window.close()


def test_the_extension_fixture_is_the_current_model(tmp_path, monkeypatch):
    """tests/fixtures/menu_pages.json must be what the player sends today (regenerate it with
    LUXACRIS_UPDATE_FIXTURES=1)."""
    import os
    menu = fixture_menu(tmp_path, monkeypatch)
    if os.environ.get('LUXACRIS_UPDATE_FIXTURES') == '1':
        FIXTURE.parent.mkdir(exist_ok=True)
        FIXTURE.write_text(json.dumps(menu, indent=1, ensure_ascii=False) + '\n', encoding='utf-8')
    assert json.loads(FIXTURE.read_text(encoding='utf-8')) == menu, \
        'Run LUXACRIS_UPDATE_FIXTURES=1 pytest tests/test_youtube_parity.py to refresh the fixture'


# ---------------------------------------------------------------- subtitle delay
def rows_by_title(menu):
    return {b.property('title'): b for b in menu.body.findChildren(QPushButton) if b.property('title')}


def test_both_gear_menus_have_subtitle_delay_from_one_definition(window):
    menu = window.settings_menu
    menu.open_page('subtitles')
    row = rows_by_title(menu)['Subtitle delay']
    assert row.accessibleName() == 'Subtitle delay 0 ms'
    row.click()
    assert menu.page == 'sub_delay'
    titles, texts = rendered(menu)
    want_titles, want_texts = expected(subtitle_delay_rows(window))
    assert titles == want_titles == ['\u22121 s', '\u2212100 ms', '+100 ms', '+1 s', 'Reset']
    assert [t for t in texts if t in want_texts] == want_texts
    assert want_texts == [SUBTITLE_DELAY_NOTE, 'Now 0 ms · Z / X: 100 ms']
    menu.hide()


def test_subtitle_delay_steps_stay_on_the_page_and_say_it_on_the_osd(window, monkeypatch):
    shown = []
    monkeypatch.setattr(window, 'show_text', lambda text, ms=2000: shown.append(text))
    menu = window.settings_menu
    menu.open_page('sub_delay')
    rows_by_title(menu)['+100 ms'].click()
    rows_by_title(menu)['+1 s'].click()
    assert window.subtitle_delay() == 1.1 and menu.page == 'sub_delay'
    assert shown[-1] == 'Subtitle delay +1100 ms'
    assert menu.focusWidget().property('title') == '+1 s'
    assert 'Now +1100 ms' in rendered(menu)[1][1]
    rows_by_title(menu)['Reset'].click()
    assert window.subtitle_delay() == 0 and shown[-1] == 'Subtitle delay 0 ms'
    menu.hide()


def test_z_and_x_move_the_subtitles_in_both_players(window, monkeypatch):
    shown = []
    monkeypatch.setattr(window, 'show_text', lambda text, ms=2000: shown.append(text))
    if hasattr(window, 'home_visible'):     # the Local Player's player keys act once a file is open
        monkeypatch.setattr(window, 'home_visible', lambda: False)
    none = Qt.KeyboardModifier.NoModifier
    window.key_action(Qt.Key.Key_X, none)()
    window.key_action(Qt.Key.Key_X, none)()
    window.key_action(Qt.Key.Key_Z, none)()
    assert window.subtitle_delay() == 0.1 and shown == ['Subtitle delay +100 ms', 'Subtitle delay +200 ms',
                                                        'Subtitle delay +100 ms']


def test_the_browser_sets_the_subtitle_delay(tmp_path, monkeypatch):
    from luxacris.browser_bridge import BrowserBridge
    video = 'aqz-KE-bpKQ'
    assert validate({'action': 'subtitleDelay', 'video': video, 'value': -1.5})['value'] == -1.5
    for bad in (61, True, '0.1', None):
        with pytest.raises(ValueError):
            validate({'action': 'subtitleDelay', 'video': video, 'value': bad})
    window = make_youtube(tmp_path, monkeypatch)
    bridge = None
    try:
        bridge = BrowserBridge(window, name=f'luxacris-parity-delay-{os.getpid()}-{id(window)}')
        window.source = f'https://www.youtube.com/watch?v={video}'
        bridge.page_video = video  # as a page's hand-over of it, whose open records it
        window.loaded = True
        state = bridge.handle({'action': 'subtitleDelay', 'video': video, 'value': 0.2})
        assert window.subtitle_delay() == 0.2 and state['subtitleDelay'] == 0.2
        assert state['menu']['sub_delay']['value'] == '+200 ms'
        assert state['menu']['sub_delay']['parent'] == 'subtitles'
    finally:
        if bridge is not None:
            bridge.close()
        window.close()


# ---------------------------------------------------------------- size and position
def test_both_gear_menus_have_size_and_position_from_one_definition(window, monkeypatch):
    """Subtitles ▸ Size and position (subtitle_size.rows) in both players: its row on the Subtitles page, its
    page's note and rows; a pick stays on the page, is said, sent to mpv at once and kept in the player's settings."""
    shown, sent = [], []
    monkeypatch.setattr(window, 'show_text', lambda text, ms=2000: shown.append((text, ms)))
    monkeypatch.setattr(type(window.backend), 'connected', property(lambda self: True))
    monkeypatch.setattr(window.backend, 'set', lambda key, value: sent.append((key, value)))
    menu = window.settings_menu
    menu.open_page('subtitles')
    row = rows_by_title(menu)['Size and position']
    assert row.accessibleName() == 'Size and position 100 %'
    row.click()
    assert menu.page == 'sub_style'
    titles, texts = rendered(menu)
    assert (titles, texts) == expected(subtitle_size.rows(window.subtitle_style, window.lowest_position()))
    assert titles == ['Larger', 'Smaller', 'Higher', 'Lower', 'In black bars'] and texts == [subtitle_size.NOTE]
    for title in ('Larger', 'Larger', 'Smaller', 'Higher', 'In black bars'):
        rows_by_title(menu)[title].click()
    assert window.subtitle_style == (1.1, 98, True) and menu.page == 'sub_style'
    assert menu.focusWidget().property('title') == 'In black bars'
    assert shown == [('Subtitle size 110 %', 1500), ('Subtitle size 120 %', 1500), ('Subtitle size 110 %', 1500),
                     ('Subtitle position 98 %', 1500), ('Subtitles in black bars', 2000)]
    assert ('sub-scale', 1.1) in sent and ('sub-pos', 98) in sent and ('sub-ass-force-margins', True) in sent
    assert subtitle_size.restored(window.settings) == (1.1, 98, True)
    assert rendered(menu)[0][-1] == 'Reset'
    rows_by_title(menu)['Reset'].click()
    assert window.subtitle_style == (1.0, 100, True) and shown[-1] == ('Subtitle position 100 % (default)', 1500)
    assert 'Reset' not in rendered(menu)[0]
    menu.open_page('subtitles')
    assert rows_by_title(menu)['Size and position'].accessibleName() == 'Size and position 100 % · in bars'
    menu.open_page('sub_style')
    rows_by_title(menu)['In black bars'].click()
    assert not window.subtitle_style.in_bars and shown[-1] == ('Subtitles in the picture', 2000)
    menu.hide()


def test_size_and_position_keys_in_both_players_with_the_menu_open_and_closed(window, monkeypatch):
    """= (or +) / - and Shift+Up / Shift+Down, as the local player has them, pressed as a viewer presses them (the
    window's key handling; focus and the popup stood in for, as test_keyboard_controls does). With the gear menu
    open, Shift+Up / Shift+Down move the menu's focus, as its arrows do in both players, and = still sizes the
    subtitles, the open page showing it; closed, they move the subtitles."""
    shown = []
    monkeypatch.setattr(window, 'show_text', lambda text, ms=2000: shown.append(text))
    if hasattr(window, 'home_visible'):     # the local player's player keys act once a file is open
        monkeypatch.setattr(window, 'home_visible', lambda: False)
    window.loaded = True
    window.show()
    focus, popup = [window.video], [None]
    monkeypatch.setattr(QApplication, 'activeWindow', staticmethod(lambda: window))
    monkeypatch.setattr(QApplication, 'focusWidget', staticmethod(lambda: focus[0]))
    monkeypatch.setattr(QApplication, 'activePopupWidget', staticmethod(lambda: popup[0]))
    K, none, shift = Qt.Key, Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ShiftModifier
    menu = window.settings_menu

    def press(key, modifiers=none):
        QTest.keyClick(focus[0], key, modifiers)
        QApplication.processEvents()        # an open page is drawn again after a change (refresh_picture)
    menu.open_page('sub_style')
    popup[0], focus[0] = menu, menu.focusWidget()
    before = menu.focusWidget().property('title')
    press(K.Key_Down, shift)
    assert window.subtitle_style == (1.0, 100, False) and shown == []
    assert menu.focusWidget().property('title') not in (None, before)
    press(K.Key_Up, shift)
    assert window.subtitle_style == (1.0, 100, False) and menu.focusWidget().property('title') == before
    press(K.Key_Equal)
    assert window.subtitle_style.scale == 1.1 and ('Larger', '110 %') in {(t, v) for t, v, _, _ in rendered_rows(menu)}
    menu.open_page('subtitles')             # the Subtitles page's row says the size too
    focus[0] = menu.focusWidget()
    press(K.Key_Equal)
    assert rows_by_title(menu)['Size and position'].accessibleName() == 'Size and position 120 %'
    menu.hide()
    popup[0], focus[0] = None, window.video
    for key, modifiers in ((K.Key_Plus, shift), (K.Key_Minus, none), (K.Key_Up, shift), (K.Key_Down, shift),
                           (K.Key_Down, shift)):
        press(key, modifiers)
    assert window.subtitle_style == (1.2, 100, False)      # no track: text's lowest place
    assert shown == ['Subtitle size 110 %', 'Subtitle size 120 %', 'Subtitle size 130 %', 'Subtitle size 120 %',
                     'Subtitle position 98 %', 'Subtitle position 100 % (default)', 'Subtitle position 100 % (default)']


def test_the_youtube_window_keeps_its_size_and_position_and_sends_it_to_a_new_mpv(tmp_path, monkeypatch):
    """Kept in the YouTube player's own settings for all its videos, as the local player keeps its own; a new
    mpv gets the size, the position and In black bars."""
    from luxacris.backend import MpvBackend
    kept = QSettings(str(tmp_path / 'kept.ini'), QSettings.Format.IniFormat)
    subtitle_size.save(kept, subtitle_size.Style(1.3, 96, True))
    kept.sync()
    window = make_youtube(tmp_path, monkeypatch, name='kept')
    sent = []
    try:
        assert window.subtitle_style == (1.3, 96, True)
        monkeypatch.setattr(MpvBackend, 'connected', property(lambda self: True))
        monkeypatch.setattr(window.backend, 'set', lambda key, value: sent.append((key, value)))
        window.place_subtitles(fresh=True)
        assert dict(sent) == {'sub-scale': 1.3, 'secondary-sub-scale': 1.3, 'sub-pos': 96, 'sub-margin-y': 34,
                              'sub-ass-force-margins': True}
    finally:
        window.close()


def test_the_browser_sets_the_subtitle_size_and_position(tmp_path, monkeypatch):
    """The in-page menu's page and its changes ('subtitleStyle': a change's name, subtitle_size.CHANGES) reach the
    YouTube window, which applies each to the size and position it holds, so quick picks add up; the reply carries
    the Subtitles page's row and the page. The forwarded keys the status names do the same."""
    from luxacris.browser_bridge import BrowserBridge
    video = 'aqz-KE-bpKQ'
    for name in subtitle_size.CHANGES:
        assert validate({'action': 'subtitleStyle', 'video': video, 'value': name})['value'] == name
    for bad in ('bigger', '', {'scale': 1.5}, ['larger'], None, 1):
        with pytest.raises(ValueError):
            validate({'action': 'subtitleStyle', 'video': video, 'value': bad})
    window = make_youtube(tmp_path, monkeypatch)
    shown, bridge = [], None
    monkeypatch.setattr(window, 'show_text', lambda text, ms=2000: shown.append(text))
    try:
        bridge = BrowserBridge(window, name=f'luxacris-parity-style-{os.getpid()}-{id(window)}')
        window.source = f'https://www.youtube.com/watch?v={video}'
        bridge.page_video = video  # as a page's hand-over of it, whose open records it
        window.loaded = True
        page = bridge.handle({'action': 'page', 'video': video, 'value': 'sub_style', 'page': 'sub_style'})
        assert page['pages']['sub_style']['rows'] == menu_page(window, 'sub_style')['rows']
        assert page['menuRows']['sub_style'] == {'title': 'Size and position', 'value': '100 %'}
        changes = {r['title']: r['change'] for r in page['pages']['sub_style']['rows'] if 'change' in r}
        assert changes == {'Larger': 'larger', 'Smaller': 'smaller', 'Higher': 'higher', 'Lower': 'lower',
                           'In black bars': 'in_bars'}
        # Two quick Larger picks (the second sent before the page drew the first's reply) add up, as two Higher do.
        for name in ('larger', 'larger', 'higher', 'higher'):
            state = bridge.handle({'action': 'subtitleStyle', 'video': video, 'value': name, 'page': 'sub_style'})
        assert window.subtitle_style == (1.2, 96, False)
        assert shown == ['Subtitle size 110 %', 'Subtitle size 120 %', 'Subtitle position 98 %', 'Subtitle position 96 %']
        assert state['menuRows']['sub_style']['value'] == '120 %'
        assert state['pages']['sub_style'] == {**menu_page(window, 'sub_style'),
                                               'revision': state['pageRevisions']['sub_style']}
        for name in ('lower', 'lower', 'lower', 'in_bars'):
            bridge.handle({'action': 'subtitleStyle', 'video': video, 'value': name, 'page': 'sub_style'})
        assert window.subtitle_style == (1.2, 100, True) and subtitle_size.restored(window.settings).in_bars
        bridge.handle({'action': 'subtitleStyle', 'video': video, 'value': 'in_bars', 'page': 'sub_style'})
        bridge.handle({'action': 'subtitleStyle', 'video': video, 'value': 'reset', 'page': 'sub_style'})
        assert window.subtitle_style == (1.0, 100, False)
        # The keys the page forwards, each as the window's own (the status names them).
        keys = bridge.handle({'action': 'status', 'page': None})['keys']
        for key, action, want in (('=', 'subtitles_larger', (1.1, 100, False)), ('-', 'subtitles_smaller', (1.0, 100, False)),
                                  ('Shift+ArrowUp', 'subtitles_higher', (1.0, 98, False)),
                                  ('Shift+ArrowDown', 'subtitles_lower', (1.0, 100, False))):
            assert keys[key] == action
            bridge.handle({'action': 'key', 'video': video, 'value': action})
            assert window.subtitle_style == want, action
    finally:
        if bridge is not None:
            bridge.close()
        window.close()


def taken_window(tmp_path, monkeypatch, name='taken'):
    """The YouTube window with its browser side (BrowserBridge), opens recorded, messages kept."""
    from luxacris.browser_bridge import BrowserBridge
    window = make_youtube(tmp_path, monkeypatch, name=name)
    window.shown, window.opens = [], []
    monkeypatch.setattr(window, 'show_text', lambda text, ms=2000: window.shown.append(text))
    monkeypatch.setattr(window, 'open_source', lambda **kwargs: window.opens.append(kwargs))
    bridge = BrowserBridge(window, name=f'luxacris-parity-{name}-{os.getpid()}-{id(window)}')
    window.source = 'https://www.youtube.com/watch?v=aqz-KE-bpKQ'
    bridge.page_video = 'aqz-KE-bpKQ'  # as a page's hand-over of it, whose open records it
    return window, bridge


OPENED = {'action': 'open', 'url': 'https://www.youtube.com/watch?v=aqz-KE-bpKQ', 'position': 0, 'speed': 1,
          'paused': False, 'mode': 'detached', 'language': 'en'}


def handoff(bridge, step=None, written=None):
    """A handoff carrying YouTube's caption size (step, when YouTube saved its options), or none; the size after."""
    bridge.handle({**OPENED, **({} if step is None else {'captionSize': step, 'captionWritten': written})})
    assert bridge.pending_open                  # no mpv was started: the open waits for one
    bridge._ready()
    return bridge.window.subtitle_style.scale


def test_the_youtube_player_takes_the_caption_size_chosen_on_youtube(tmp_path, monkeypatch):
    """A handoff brings the caption size set in YouTube's caption options where it changed in that browser profile
    (the extension tells: tests/extension.test.cjs), YouTube's Reset as 100 %, with when YouTube saved it. The
    YouTube player's browser side orders it against the player's own size: saved after the player's size was last
    set (here, or taken from YouTube), it becomes the size, within its range (300 % and 400 % its largest, 200 %),
    position and In black bars kept; else the player's size stays. It is taken as the request arrives, with mpv
    running or not: a size set here while a renderer restart holds the open stays, and one set while mpv plays
    counts as well."""
    import time
    import types
    from luxacris import browser_bridge
    from luxacris.backend import MpvBackend
    valid = validate({**OPENED, 'captionSize': 1, 'captionWritten': 1796766373974})
    assert (valid['captionSize'], valid['captionWritten']) == (1, 1796766373974)
    for step, written in ((5, 9), (-3, 9), (True, 9), (1.0, 9), ('1', 9), (None, 9), (1, None), (1, 0), (1, True),
                          (1, 9.0), (1, '9')):
        valid = validate({**OPENED, 'captionSize': step, 'captionWritten': written})
        assert 'captionSize' not in valid and 'captionWritten' not in valid, (step, written)
    clock = [1796766373974]                     # the player's clock (ms): a size set here is set at its time
    monkeypatch.setattr(browser_bridge, 'time', types.SimpleNamespace(time=lambda: clock[0] / 1000,
                                                                      monotonic=time.monotonic))
    window, bridge = taken_window(tmp_path, monkeypatch)
    now = clock[0]
    try:
        window.set_subtitle_style(osd=False, scale=1.3, position=96, in_bars=True)
        assert handoff(bridge) == 1.3                               # no size changed on YouTube
        assert handoff(bridge, 1, now - 60000) == 1.5 and bridge.size_chosen == now - 60000
        assert window.subtitle_style[1:] == (96, True)              # its position and In black bars stay
        for name in ('higher', 'lower', 'in_bars', 'in_bars'):      # a position is no size choice
            window.change_subtitle_style(name)
        assert bridge.size_chosen == now - 60000
        assert handoff(bridge, 0, now - 70000) == 1.5               # 100 % chosen on YouTube before the 150 % taken
        assert handoff(bridge, 2, now - 30000) == 2.0               # 200 % chosen there since
        window.change_subtitle_style('smaller')                     # 190 % set here now
        assert handoff(bridge, 0, now - 20000) == 1.9               # chosen on YouTube before the size here
        assert handoff(bridge, 0, now) == 1.9                       # ... or as it was set: not after it
        clock[0] = now + 10000
        window.change_subtitle_style('reset')                       # 100 % set here
        assert handoff(bridge, 1, now + 5000) == 1.0                # chosen on YouTube before that
        for written, (step, scale) in enumerate({-2: 0.5, -1: 0.75, 0: 1.0, 1: 1.5, 2: 2.0, 3: 2.0, 4: 2.0}.items(),
                                                now + 20000):
            assert handoff(bridge, step, written) == scale, step    # chosen there since
        assert window.shown == ['Subtitle position 94 %', 'Subtitle position 96 %', 'Subtitles in the picture',
                                'Subtitles in black bars', 'Subtitle size 190 %', 'Subtitle position 100 % (default)']
        assert len(window.opens) == 14                              # a take says nothing
        # A renderer restart holds the open: the size is taken as the request arrives, and a change here meanwhile
        # is what the new mpv gets when it is ready.
        bridge.handle({**OPENED, 'captionSize': 1, 'captionWritten': now + 30000})
        assert window.subtitle_style.scale == 1.5 and bridge.pending_open
        clock[0] = now + 40000
        window.change_subtitle_style('smaller')
        bridge._ready()
        assert window.subtitle_style.scale == 1.4 and len(window.opens) == 15
        # mpv running: taken as well, and opened at once; a size set here while it plays counts as well.
        monkeypatch.setattr(MpvBackend, 'connected', property(lambda self: True))
        monkeypatch.setattr(window.backend, 'set', lambda key, value: None)
        bridge.handle({**OPENED, 'captionSize': 2, 'captionWritten': now + 50000})
        assert window.subtitle_style.scale == 2.0 and not bridge.pending_open and len(window.opens) == 16
        clock[0] = now + 70000
        window.change_subtitle_style('smaller')
        bridge.handle({**OPENED, 'captionSize': 0, 'captionWritten': now + 60000})
        assert window.subtitle_style.scale == 1.9 and len(window.opens) == 17
        again = QSettings(str(tmp_path / 'taken.ini'), QSettings.Format.IniFormat)
        assert subtitle_size.size_chosen(again) == now + 70000
    finally:
        bridge.close()
        window.close()
    window, bridge = taken_window(tmp_path, monkeypatch)            # the next start knows the order
    try:
        assert bridge.size_chosen == now + 70000 and window.subtitle_style == (1.9, 100, True)
    finally:
        bridge.close()
        window.close()


def test_a_size_set_in_the_player_keeps_its_time_across_a_restart(tmp_path, monkeypatch):
    """The first size set in the YouTube player, before any handoff brought one: after a restart a YouTube size
    saved before it leaves it, one saved after it is taken."""
    import time
    window, bridge = taken_window(tmp_path, monkeypatch, 'restart')
    try:
        window.change_subtitle_style('larger')
        set_at = int(time.time() * 1000)
    finally:
        bridge.close()
        window.close()
    window, bridge = taken_window(tmp_path, monkeypatch, 'restart')
    try:
        assert handoff(bridge, 1, set_at - 60000) == 1.1
        assert handoff(bridge, 2, set_at + 60000) == 2.0
    finally:
        bridge.close()
        window.close()


def test_the_local_player_keeps_no_youtube_order(tmp_path, monkeypatch):
    """Only the YouTube player orders sizes against YouTube's: a size set in the local player writes its size and
    position, no time."""
    window = make_local(tmp_path, monkeypatch)
    try:
        monkeypatch.setattr(window, 'show_text', lambda text, ms=2000: None)
        window.change_subtitle_style('larger')
        window.settings.sync()
        keys = set(window.settings.allKeys())
    finally:
        window.close()
    assert window.subtitle_style.scale == 1.1 and 'subtitles/scale' in keys
    assert subtitle_size.CHOSEN_KEY not in keys



def test_size_and_position_read_back_from_the_file_as_kept(tmp_path):
    """As the next start reads them: the file's text, not this process's cache of it; out of range, the nearest in
    range; when the size was last set, kept beside it, where it can be read (else before any choice)."""
    path = tmp_path / 'player.ini'
    path.write_text('[subtitles]\nscale=5\nposition=130\nposition_bars=false\nsize_chosen=soon\n', encoding='utf-8')
    kept = QSettings(str(path), QSettings.Format.IniFormat)
    assert subtitle_size.restored(kept) == (2.0, 120, False) and subtitle_size.size_chosen(kept) == 0
    path.write_text('[subtitles]\nscale=0.75\nposition=110\nposition_bars=true\nsize_chosen=1796766373974\n',
                    encoding='utf-8')
    kept = QSettings(str(path), QSettings.Format.IniFormat)
    assert subtitle_size.restored(kept) == (0.75, 110, True) and subtitle_size.size_chosen(kept) == 1796766373974


def test_lower_and_higher_move_the_kind_of_subtitles_playing(window, monkeypatch):
    """Lower and Higher step from where the playing subtitles show, to their kind's lowest place (view_math): image
    subtitles to 120, text and styled ones to 100, saying where they are ("(default)" at 100); a track switch alone
    keeps a lower image position, which text shows at 100, and Higher there moves them at once. Both players send
    mpv the place the kind shows at."""
    from luxacris.backend import MpvBackend
    shown, sent = [], []
    monkeypatch.setattr(window, 'show_text', lambda text, ms=2000: shown.append(text))
    monkeypatch.setattr(MpvBackend, 'connected', property(lambda self: True))
    monkeypatch.setattr(window.backend, 'set', lambda key, value: sent.append((key, value)))
    track = {'type': 'sub', 'id': 1, 'codec': 'hdmv_pgs_subtitle'}
    monkeypatch.setattr(window, 'subtitle_track', lambda: track)

    def rows():         # the page as the in-page menu gets it (both players' gear menus render the same rows)
        return {r['title']: r.get('value') for r in menu_page(window, 'sub_style')['rows'] if 'title' in r}
    for _ in range(11):
        window.change_subtitle_style('lower')
    assert window.subtitle_style.position == 120 and shown[-2:] == ['Subtitle position 120 %'] * 2
    assert rows()['Higher'] == '120 %'
    track['codec'] = 'subrip'                       # a text track now: the kept 120 shows at 100
    window.place_subtitles(fresh=True)
    assert dict(sent)['sub-pos'] == 100 and rows()['Higher'] == '100 %'
    window.change_subtitle_style('lower')
    assert window.subtitle_style.position == 120 and shown[-1] == 'Subtitle position 100 % (default)'
    track['codec'] = 'hdmv_pgs_subtitle'            # back to the image track: as low as before
    window.place_subtitles()
    assert dict(sent)['sub-pos'] == 120
    track['codec'] = 'ass'
    sent.clear()
    window.change_subtitle_style('higher')          # moves at once, from where it shows
    assert window.subtitle_style.position == 98 and shown[-1] == 'Subtitle position 98 %' and ('sub-pos', 98) in sent
    for _ in range(3):
        window.change_subtitle_style('lower')
    assert window.subtitle_style.position == 100 and shown[-3:] == ['Subtitle position 100 % (default)'] * 3



def test_a_new_mpv_gets_the_size_and_position_again(tmp_path, monkeypatch):
    from luxacris.backend import MpvBackend
    window = make_youtube(tmp_path, monkeypatch, name='again')
    sent = []
    try:
        monkeypatch.setattr(MpvBackend, 'connected', property(lambda self: True))
        monkeypatch.setattr(window.backend, 'set', lambda key, value: sent.append((key, value)))
        window.set_subtitle_style(osd=False, scale=1.3, in_bars=True)
        sent.clear()
        window.place_subtitles(fresh=True)      # a new mpv has none of it
        assert dict(sent)['sub-scale'] == 1.3 and dict(sent)['sub-ass-force-margins'] is True
    finally:
        window.close()


# ---------------------------------------------------------------- the I overlay
def playing_youtube(window):
    """The YouTube window as it is while a VP9 stream with English Opus audio plays."""
    window.source = 'https://www.youtube.com/watch?v=aqz-KE-bpKQ'
    window.loaded = True
    window.title.setText('Big Buck Bunny')
    window.hwdec = 'd3d11va'
    window.media_tracks = [
        {'type': 'video', 'id': 1, 'selected': True, 'codec': 'vp9', 'demux-w': 1920, 'demux-h': 1080,
         'demux-fps': 25.0},
        {'type': 'audio', 'id': 1, 'selected': True, 'codec': 'opus', 'lang': 'en', 'demux-channel-count': 2,
         'demux-samplerate': 48000}]
    window.video_params = {'w': 1920, 'h': 1080, 'pixelformat': 'yuv420p', 'hw-pixelformat': 'yuv420p',
                           'gamma': 'bt.1886', 'primaries': 'bt.709', 'colormatrix': 'bt.709', 'levels': 'limited'}


def test_the_youtube_window_shows_the_i_overlay_as_the_standalone(tmp_path, monkeypatch):
    """I, the control-bar button and the context menu show the signal path on mpv's OSD: the
    video, Input, Processing, Renderer and Audio, refreshed every second; off clears it."""
    from PySide6.QtWidgets import QMenu
    from luxacris.player_ui import ON_STYLE
    window = make_youtube(tmp_path, monkeypatch)
    shown = []
    monkeypatch.setattr(window, 'show_text', lambda text, ms=2000: shown.append((text, ms)))
    try:
        playing_youtube(window)
        assert window.info_button.accessibleName() == 'Playback info (I)'
        window.key_action(Qt.Key.Key_I, Qt.KeyboardModifier.NoModifier)()
        assert window.info_visible and window.info_timer.isActive()
        assert window.info_button.styleSheet() == ON_STYLE
        lines = shown[-1][0].split('\n')
        assert shown[-1][1] == window.INFO_INTERVAL_MS + 500
        assert lines[0] == 'Big Buck Bunny'
        assert lines[1].startswith('Input: YouTube · VP9 · 1920×1080 · 25 fps · 8-bit 4:2:0 · hardware decoding')
        assert 'Processing:' in lines
        assert lines[-1] == 'Audio: English · Opus 2.0 · 48 kHz'
        context = QMenu(window)
        window.context_actions(context)
        info = next(a for a in context.actions() if a.text() == 'Playback info\tI')
        assert info.isCheckable() and info.isChecked()
        info.trigger()
        assert not window.info_visible and not window.info_timer.isActive() and shown[-1] == ('', 0)
        assert not window.info_button.styleSheet()
        window.info_button.click()
        assert window.info_visible
        context.deleteLater()
    finally:
        window.close()


def test_the_overlay_before_a_video_says_so(tmp_path, monkeypatch):
    window = make_youtube(tmp_path, monkeypatch)
    shown = []
    monkeypatch.setattr(window, 'show_text', lambda text, ms=2000: shown.append(text))
    try:
        window.toggle_info()
        assert shown[-1].split('\n') == ['No video', 'Audio: none']
    finally:
        window.close()


def test_the_browser_turns_the_overlay_on_and_reads_it(tmp_path, monkeypatch):
    from luxacris.browser_bridge import BrowserBridge
    video = 'aqz-KE-bpKQ'
    for bad in (1, 'on', None):
        with pytest.raises(ValueError):
            validate({'action': 'info', 'video': video, 'value': bad})
    window = make_youtube(tmp_path, monkeypatch)
    monkeypatch.setattr(window, 'show_text', lambda text, ms=2000: None)
    bridge = None
    try:
        bridge = BrowserBridge(window, name=f'luxacris-parity-info-{os.getpid()}-{id(window)}')
        playing_youtube(window)
        bridge.page_video = video  # as a page's hand-over of it, whose open records it
        assert bridge.state()['info'] is False
        state = bridge.handle({'action': 'info', 'video': video, 'value': True})
        assert window.info_visible and state['info'] is True
        state = bridge.handle({'action': 'info', 'video': video, 'value': False})
        assert not window.info_visible and state['info'] is False
    finally:
        if bridge is not None:
            bridge.close()
        window.close()


@pytest.mark.integration
def test_a_real_mpv_shows_the_youtube_overlay_and_takes_z_and_x(tmp_path):
    """The YouTube window over a real mpv (a local Y4M clip): the overlay names the clip's input,
    the renderer in use and what runs; Z / X reach mpv's sub-delay."""
    import time
    from test_player import make_clip, wait_until
    from luxacris.app import PlayerWindow
    app = QApplication.instance() or QApplication([])
    clip = tmp_path / 'gradient.y4m'
    make_clip(clip)
    window = PlayerWindow(str(clip), settings=QSettings(str(tmp_path / 'p.ini'), QSettings.Format.IniFormat))
    shown, responses = [], {}
    original = window.show_text
    window.show_text = lambda text, ms=2000: (shown.append(text), original(text, ms))
    window.backend.event.connect(lambda m: responses.update({m['request_id']: m}) if 'request_id' in m else None)
    window.show()

    def query(prop):
        request = window.backend.command('get_property', prop)
        wait_until(app, lambda: request in responses)
        return responses[request].get('data')
    try:
        wait_until(app, lambda: window.loaded and window.position > 0 and window.gpu_context, 20)
        assert query('video-sync') == 'display-resample'
        window.browser_refresh.set_sync('audio')
        assert query('video-sync') == 'audio'
        window.key_action(Qt.Key.Key_X, Qt.KeyboardModifier.NoModifier)()
        window.key_action(Qt.Key.Key_X, Qt.KeyboardModifier.NoModifier)()
        assert abs(query('sub-delay') - 0.2) < 1e-6 and shown[-1] == 'Subtitle delay +200 ms'
        window.toggle_info()
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            app.processEvents()
        lines = shown[-1].split('\n')
        assert lines[1].startswith('Input: Y4M · ') and '320×180' in lines[1] and '24 fps' in lines[1], lines
        assert 'Processing:' in lines and any(line.startswith('Renderer: ') for line in lines), lines
        assert lines[-1].startswith('Audio: '), lines
        window.toggle_info()
        assert shown[-1] == ''
    finally:
        window.close()


@pytest.mark.integration
def test_the_page_sync_switch_controls_the_renderers_clock(tmp_path):
    from PySide6.QtWidgets import QWidget
    from conftest import background_window, styled_app
    from luxacris.app import PlayerWindow
    from luxacris.browser_bridge import BrowserBridge
    from test_overlay import frame
    from test_player import make_clip, wait_until
    app = styled_app()
    clip = tmp_path / 'gradient.y4m'
    make_clip(clip)
    window = PlayerWindow(str(clip), QSettings(str(tmp_path / 'page.ini'), QSettings.Format.IniFormat))
    bridge = window.browser_bridge = BrowserBridge(window, name=f'luxacris-page-sync-{os.getpid()}')
    browser = QWidget()
    browser.resize(1000, 700)
    background_window(browser)
    browser.show()
    rect = browser.frameGeometry()
    bridge.overlay.surface.viewport = lambda _: (int(browser.winId()), (rect.x(), rect.y(), rect.width(), rect.height()))
    responses = {}
    window.backend.event.connect(lambda m: responses.update({m['request_id']: m}) if 'request_id' in m else None)

    def query(name):
        request = window.backend.command('get_property', name)
        wait_until(app, lambda: request in responses)
        return responses.pop(request).get('data')

    try:
        window.show()
        wait_until(app, lambda: window.loaded and window.position > 0 and window.display_fps)
        window.set_picture({'motion': 'Off'})
        hz = query('display-fps')
        bridge.overlay.attach()
        value = frame()
        value.update(dpr=1, rect=dict(x=20, y=30, width=800, height=450))
        bridge.overlay.update(value)
        bridge.overlay.timer.stop()
        assert bridge.overlay.visible and not any(window.frameGeometry().intersects(s.geometry()) for s in app.screens())
        # A local test clip has no YouTube ID. The menu dispatch itself is covered at the bridge with a YouTube source.
        for mode, active in [('audio', False), ('display-resample', True)]:
            row = menu_pages(window)['motion']['rows'][-1]
            window.set_display_setup(**row['change'])
            wait_until(app, lambda: query('display-sync-active') is active)
            assert query('video-sync') == mode
        assert query('display-fps') == pytest.approx(hz, abs=0.1)
        assert not window.motion_running and window.refresh_rate_now() is None
    finally:
        window.close()
        browser.close()


def test_both_players_start_mpv_with_the_osd_size_the_overlay_wraps_for(tmp_path, monkeypatch):
    """picture_status.fit wraps the I overlay at 80 characters for osd-font-size 28; mpv's default
    is 30, so both players pass the same size."""
    from luxacris import picture_status
    from luxacris.backend import MpvBackend
    started = []
    youtube, local = make_youtube(tmp_path, monkeypatch), make_local(tmp_path, monkeypatch)
    monkeypatch.setattr(MpvBackend, 'start', lambda self, window_id, extra=(), *rest, **kw: started.append(list(extra)))
    try:
        youtube._start_backend()
        local._start_backend()
        sizes = [[a for a in extra if a.startswith('--osd-font-size=')] for extra in started]
        assert sizes == [['--osd-font-size=28'], ['--osd-font-size=28']]
        assert picture_status.OSD_FONT_SIZE == 28 and picture_status.WIDTH == 80
    finally:
        youtube.close()
        local.close()


# ---------------------------------------------------------------- the Advanced window


def test_advanced_keeps_only_what_no_gear_menu_has(tmp_path, monkeypatch):
    """The YouTube window's Advanced window holds mpv's deband threshold and grain and the stats line
    (with the Playback log button); every control it no longer shows has a home in the gear menu
    (Your shaders, design 11.32)."""
    from PySide6.QtGui import QFont
    window = make_youtube(tmp_path, monkeypatch)
    try:
        dialog = window.advanced
        assert dialog.windowTitle() == 'Advanced picture settings'
        for kept in (window.strength, window.grain, window.stats):
            assert dialog.isAncestorOf(kept), kept
            assert kept.font().featureValue(QFont.Tag('tnum')) == 1, kept     # live readings hold their width
        moved = {'quality': window.quality, 'speed': window.speed, 'subtitles': window.subtitles,
                 'sub_delay': window.sub_delay, 'compare': window.compare, 'deband': window.deband,
                 'debander': window.debander, 'deband_strength': window.deband_strength,
                 'deinterlace': window.deinterlace, 'artifacts': window.artifacts, 'restorer': window.restorer,
                 'rescale': window.rescale, 'sharpen': window.sharpen, 'sharpener': window.sharpener,
                 'motion': window.motion, 'dither': window.dither}
        assert not any(dialog.isAncestorOf(widget) for widget in moved.values())
        assert not window.sidebar.isVisibleTo(window)
        texts = [b.text() for b in dialog.findChildren(QPushButton)]
        assert texts == ['Playback log']
        # Their homes: the gear menu's main page, Subtitles/CC, and the Post-processing pages.
        menu = window.settings_menu
        assert {'Playback speed', 'Quality', 'Subtitles/CC', 'Post-processing'} <= {r[0] for r in menu.main_rows()}
        menu.open_page('subtitles')
        titles, _ = rendered(menu)
        assert {'Load subtitles…', 'Subtitle delay'} <= set(titles)
        menu.hide()
        pages = menu_pages(window)
        assert {r.get('title') for r in pages['post']['rows']} >= {
            'Deinterlacing', 'Artifact removal', 'Debanding', 'Rescale', 'Motion', 'Sharpening', 'Dithering',
            'Your shaders', 'Compare original'}
        assert not {'Deband again after sharpening'} & {r.get('title') for r in pages['post']['rows']}
        assert {'artifacts', 'deband', 'motion', 'sharpen', 'dither', 'deinterlace', 'sub_delay'} <= set(pages)
        assert 'deband_again' not in pages
        window.debander.setCurrentText('mpv built-in')
        assert 'mpv strength' in [r.get('text') for r in menu_pages(window)['deband']['rows']]
        # Off means off: threshold and grain act only while mpv's deband runs; greyed, each says why in its caption
        # and its tooltip (design 10 R6), never in a line of its own under them.
        from luxacris.app import MPV_DEBAND_OFF

        def fields():
            return [(field.isEnabled(), caption.text(), field.toolTip())
                    for field, caption, _, _ in window.mpv_deband_fields]
        titles = ['mpv deband threshold', 'Grain · masks remaining bands']
        assert all(dialog.isAncestorOf(field) and dialog.isAncestorOf(caption)
                   for field, caption, _, _ in window.mpv_deband_fields)
        assert [(on, caption) for on, caption, _ in fields()] == [(True, title) for title in titles]
        assert all(tip.startswith(("How much mpv's", "Noise mpv's")) for _, _, tip in fields())
        greyed = [(False, f'{title} · needs mpv built-in', MPV_DEBAND_OFF) for title in titles]
        window.deband.setChecked(False)
        assert fields() == greyed
        window.deband.setChecked(True)
        window.debander.setCurrentText('Auto')
        assert fields() == greyed
        assert not [label.text() for label in dialog.findChildren(QLabel) if label.text().startswith('Used only')]
    finally:
        window.close()


def test_the_local_player_keeps_dollar_signs_in_chapter_titles(tmp_path, monkeypatch):
    window = make_local(tmp_path, monkeypatch)
    try:
        window.chapter_items = [{'index': 0, 'title': 'Make $$$ fast', 'start': 0.0}]
        window.chapter_index = 0
        assert window._chapter_text() == 'Chapter 1/1 · Make $$$$$$ fast'
    finally:
        window.close()
