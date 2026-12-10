# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The local player's Playback speed (design 11.24): the step and
position maths, and the inline control on the Video block, which the YouTube window has on its Playback speed page
and the browser's in-page menu as the slider's steps. Real mpv: tests/test_local_integration.py."""
import pytest
from PySide6.QtCore import QEvent, QPoint, QSettings, Qt
from PySide6.QtGui import QFocusEvent, QFont
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from luxacris import local_speed as S
from test_local_player import make_window

K = Qt.Key


# -- the maths
def test_the_steps_are_22_equal_intervals_from_a_quarter_to_four():
    assert S.STEPS == (0.25, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0, 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.7, 1.8,
                       1.9, 2.0, 2.5, 3.0, 3.5, 4.0)
    assert S.INTERVALS == 22 and (S.LOW, S.HIGH) == (0.25, 4.0)
    for index, step in enumerate(S.STEPS):
        assert S.position(step) == pytest.approx(index)
        assert S.nearest(index) == step


def test_off_step_values_sit_between_their_steps_and_clamp():
    assert S.position(1.35) == pytest.approx(11.5)       # halfway from 1.3 (11) to 1.4 (12)
    assert S.position(0.275) == pytest.approx(0.5)       # 0.25 → 0.3
    assert S.position(2.25) == pytest.approx(18.5)       # 2.0 → 2.5
    assert S.position(3.75) == pytest.approx(21.5)
    assert S.position(0.1) == 0 and S.position(-3) == 0
    assert S.position(4) == 22 and S.position(9) == 22
    assert S.clamp(0.1) == 0.25 and S.clamp(5) == 4 and S.clamp(1.35) == 1.35
    # The slider snaps to the nearest step; a place past either end is the end.
    assert S.nearest(11.4) == 1.3 and S.nearest(11.6) == 1.4 and S.nearest(-2) == 0.25 and S.nearest(40) == 4


def test_plus_and_minus_go_to_the_next_step_from_any_value():
    assert (S.step_up(1.35), S.step_down(1.35)) == (1.4, 1.3)
    assert (S.step_up(1.4), S.step_down(1.4)) == (1.5, 1.3)
    assert (S.step_up(2.2), S.step_down(2.2)) == (2.5, 2.0)
    assert (S.step_up(2.0), S.step_down(2.5)) == (2.5, 2.0)     # the boundary: 1.9 ↔ 2 ↔ 2.5
    assert (S.step_up(0.25), S.step_down(0.3)) == (0.3, 0.25)
    assert (S.step_up(0.27), S.step_down(0.27)) == (0.3, 0.25)
    assert S.step_up(4) == 4 and S.step_down(0.25) == 0.25       # the ends hold
    assert S.step_up(3.9) == 4 and S.step_down(3.9) == 3.5
    assert S.step_up(1, 5) == 1.5 and S.step_down(2.5, 5) == 1.6   # Page Up / Page Down
    assert S.step_up(1.0) == 1.1                 # no float drift on the 0.1 steps


def test_only_six_labels_at_their_steps():
    places = S.label_places()
    assert [text for text, _ in places] == ['0.25', '0.5', '1', '1.5', '2', '4']
    assert [fraction * 22 for _, fraction in places] == pytest.approx([0, 3, 8, 13, 18, 22])


@pytest.mark.parametrize('typed, speed', [('1.35', 1.35), ('1,35', 1.35), ('1.35×', 1.35), (' 2 x', 2.0),
                                          ('0.1', 0.25), ('0', 0.25), ('9', 4.0), ('.5', 0.5), ('1.125', 1.125),
                                          ('', None), ('.', None), ('×', None), ('abc', None), ('1.2.3', None)])
def test_a_typed_value_is_kept_as_typed_and_clamped(typed, speed):
    assert S.parse(typed) == speed


def test_the_field_shows_the_value_as_typed():
    assert [S.text(v) for v in (1.0, 1.35, 0.25, 4.0, 1.125)] == ['1', '1.35', '0.25', '4', '1.125']


# -- the control on the Video block
def control_of(window):
    menu = window.settings_menu
    menu.open_block('video')
    return menu, menu.speed_control


def test_the_inline_control_is_the_video_blocks_first_entry(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        menu, control = control_of(window)
        assert menu.rows.itemAt(1).widget() is control        # after the back row
        assert 'speed' not in [row[3] for row in menu.video_rows()]
        names = [b.accessibleName() for b in menu.body.findChildren(QPushButton)]
        assert not any(name.startswith('Playback speed') for name in names)   # no preset row, no page
        assert control.field.text() == '1×' and control.slider.value() == 800
        assert control.field.font().featureValue(QFont.Tag('tnum')) == 1     # its digits hold their width
        assert (control.minus.toolTip(), control.plus.toolTip()) == ('Slower', 'Faster')
        assert control.slider.accessibleName() == 'Playback speed' and control.slider.accessibleDescription() == '1×'
        # Left to right: minus, slider, plus, the value.
        xs = [w.mapTo(control, QPoint(0, 0)).x() for w in (control.minus, control.slider, control.plus, control.field)]
        assert xs == sorted(xs)
        # The labels stay inside the sheet's width.
        assert control.width() <= menu.width()
    finally:
        window.close()


def test_a_typed_value_reaches_mpv_as_typed_and_plus_minus_step_from_it(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        menu, control = control_of(window)
        field, slider = control.field, control.slider
        field.setFocus()
        assert menu.focusWidget() is field

        def type_in(text):
            field.selectAll()
            QTest.keyClicks(field, text)
            QTest.keyClick(field, K.Key_Return)
        type_in('1.35')
        assert window.speed.value() == 1.35 and ('speed', 1.35) in fake.sets()
        assert field.text() == '1.35×' and slider.value() == 1150 and menu.page == 'video' and menu.isVisible()
        control.plus.click()
        assert window.speed.value() == 1.4 and slider.value() == 1200 and field.text() == '1.4×'
        type_in('1.35')
        control.minus.click()
        assert window.speed.value() == 1.3
        # Clamped, and the field, the slider and the model agree.
        type_in('0,1')
        assert (window.speed.value(), field.text(), slider.value()) == (0.25, '0.25×', 0)
        assert not control.minus.isEnabled() and control.plus.isEnabled()
        type_in('9')
        assert (window.speed.value(), field.text(), slider.value()) == (4.0, '4×', 2200)
        assert not control.plus.isEnabled()
        type_in('1.125')     # three decimals survive the player's speed box
        assert window.speed.value() == 1.125 and ('speed', 1.125) in fake.sets()
        # Nothing typed puts the speed back.
        type_in('')
        assert field.text() == '1.125×' and window.speed.value() == 1.125
        # Typed but not entered: leaving the field keeps the speed in effect.
        field.selectAll()
        QTest.keyClicks(field, '3')
        assert menu.editing()
        QTest.keyClick(field, K.Key_Up)            # Up and Down still move between rows
        assert menu.focusWidget() is slider
        # The menu is never activated in tests, so Qt sends the field no FocusOut: send it.
        QApplication.sendEvent(field, QFocusEvent(QEvent.Type.FocusOut, Qt.FocusReason.TabFocusReason))
        assert field.text() == '1.125×' and window.speed.value() == 1.125 and not menu.editing()
    finally:
        window.close()


def test_the_slider_snaps_to_the_steps_under_the_mouse_and_the_keys(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        menu, control = control_of(window)
        slider = control.slider
        window.speed.setValue(1.35)                 # a typed value, between 1.3 and 1.4
        assert slider.value() == 1150
        inset, travel = slider.inset(), slider.width() - 2 * slider.inset()

        def press(place):
            x = round(inset + place / 22 * travel)
            QTest.mousePress(slider, Qt.MouseButton.LeftButton, pos=QPoint(x, slider.height() // 2))
            QTest.mouseRelease(slider, Qt.MouseButton.LeftButton, pos=QPoint(x, slider.height() // 2))
        press(11.3)
        assert window.speed.value() == 1.3 and slider.value() == 1100      # back onto a step
        press(19.2)
        assert window.speed.value() == 2.5
        press(-5)
        assert window.speed.value() == 0.25
        press(30)
        assert window.speed.value() == 4.0
        # The keys: the arrows along the slider walk the steps; the menu keeps Up and Down.
        slider.setFocus()
        window.speed.setValue(1.35)
        QTest.keyClick(slider, K.Key_Right)
        assert window.speed.value() == 1.4 and menu.page == 'video'
        window.speed.setValue(1.35)
        QTest.keyClick(slider, K.Key_Left)
        assert window.speed.value() == 1.3 and menu.isVisible()     # Left did not go back
        QTest.keyClick(slider, K.Key_PageUp)
        assert window.speed.value() == 1.8
        QTest.keyClick(slider, K.Key_End)
        assert window.speed.value() == 4.0
        QTest.keyClick(slider, K.Key_Home)
        assert window.speed.value() == 0.25
        assert ('speed', 0.25) in fake.sets()
        QTest.keyClick(slider, K.Key_Down)
        assert menu.focusWidget() is control.field
        QTest.keyClick(control.field, K.Key_Down)               # past the control: the next row
        assert isinstance(menu.focusWidget(), QPushButton) and menu.focusWidget().property('title')
        # Escape still goes back (the block's top page: closed).
        slider.setFocus()
        QTest.keyClick(slider, K.Key_Escape)
        assert not menu.isVisible()
    finally:
        window.close()


def test_the_sliders_page_keys_stay_with_it_not_the_players_shortcuts(tmp_path, monkeypatch):
    """Home, End, Page Up and Page Down on the menu's slider move the speed: the player's filter
    finds the slider by the menu's own focus child, as it finds the field, since QApplication may
    not report it (the popup is not always activated), so Start over and the chapter keys stay out."""
    from PySide6.QtGui import QKeyEvent
    from luxacris import app as app_module
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        menu, control = control_of(window)
        control.slider.setFocus()
        assert menu.focusWidget() is control.slider
        monkeypatch.setattr(app_module.QApplication, 'activeWindow', staticmethod(lambda: menu))
        monkeypatch.setattr(app_module.QApplication, 'focusWidget', staticmethod(lambda: None))
        called = []
        monkeypatch.setattr(window, 'key_action', lambda key, modifiers: lambda: called.append(key))
        press = lambda key: QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier)
        for key in (K.Key_Home, K.Key_End, K.Key_PageUp, K.Key_PageDown):
            assert window.eventFilter(control.slider, press(key)) is False, key
        assert not called
        # the slider then takes them (QTest delivers to it as Qt would)
        window.speed.setValue(1.0)
        QTest.keyClick(control.slider, K.Key_PageDown)
        assert window.speed.value() == 0.5
        # a row of the menu holding the focus leaves them to the player's shortcuts
        row = next(b for b in menu.body.findChildren(QPushButton) if b.property('title'))
        row.setFocus()
        assert window.eventFilter(row, press(K.Key_Home)) is True and called == [K.Key_Home]
    finally:
        window.close()


def test_escape_while_typing_discards_the_value_then_closes(tmp_path, monkeypatch):
    """The first Escape in the field with a value typed puts the speed in effect back and keeps
    the block open; the next one goes back (the block's top page: closed)."""
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        menu, control = control_of(window)
        field = control.field
        window.speed.setValue(1.25)
        field.setFocus()
        field.selectAll()
        QTest.keyClicks(field, '3')
        assert field.text() == '3' and menu.editing()
        QTest.keyClick(field, K.Key_Escape)
        assert field.text() == '1.25×' and not field.isModified() and not menu.editing()
        assert menu.isVisible() and menu.page == 'video' and menu.focusWidget() is field
        assert window.speed.value() == 1.25 and ('speed', 3.0) not in fake.sets()
        QTest.keyClick(field, K.Key_Escape)
        assert not menu.isVisible()
    finally:
        window.close()


def test_the_control_follows_the_speed_and_survives_a_rebuild(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch, {'speed': 1.125})
    try:
        assert window.speed.value() == 1.125           # a saved typed speed keeps its decimals
        from PySide6.QtCore import QCoreApplication, SIGNAL
        changed = SIGNAL('valueChanged(double)')
        listening = window.speed.receivers(changed)    # without a control
        menu, control = control_of(window)
        assert window.speed.receivers(changed) == listening + 1
        assert control.field.text() == '1.125×'
        window.speed.setValue(2.5)                     # from elsewhere: the control follows
        assert (control.field.text(), control.slider.value()) == ('2.5×', 1900)
        # A live value change rebuilds the page, but never under a value being typed.
        control.field.setFocus()
        control.field.selectAll()
        QTest.keyClicks(control.field, '1.2')
        menu.shown = ('changed',)
        menu.refresh_values()
        assert menu.speed_control is control and control.field.text() == '1.2'
        QTest.keyClick(control.field, K.Key_Return)
        assert window.speed.value() == 1.2
        menu.shown = ('changed',)
        menu.refresh_values()
        assert menu.speed_control is not control and menu.focusWidget() is menu.speed_control.field
        # A page closed: the old control no longer listens (and nothing breaks).
        menu.hide()
        menu.open_block('audio')
        assert menu.speed_control is None
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)   # the old page goes
        assert window.speed.receivers(changed) == listening      # the deleted controls stopped listening
        window.speed.setValue(0.5)
        assert ('speed', 0.5) in fake.sets()
    finally:
        window.close()


def test_a_held_slider_or_button_keeps_the_page_until_let_go(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        menu, control = control_of(window)
        slider = control.slider
        inset, y = slider.inset(), slider.height() // 2
        QTest.mousePress(slider, Qt.MouseButton.LeftButton, pos=QPoint(inset, y))
        menu.shown = ('changed',)             # a live value changed meanwhile
        menu.refresh_values()
        assert menu.speed_control is control
        QTest.mouseMove(slider, QPoint(slider.width() - inset, y))      # the drag goes on
        assert window.speed.value() == 4.0
        QTest.mouseRelease(slider, Qt.MouseButton.LeftButton, pos=QPoint(slider.width() - inset, y))
        for button in (control.minus, control.plus):
            button.setDown(True)              # held: it repeats
            menu.refresh_values()
            assert menu.speed_control is control
            button.setDown(False)
        menu.refresh_values()
        assert menu.speed_control is not control         # let go: the page is built again
    finally:
        window.close()


def test_the_sounds_delay_re_renders_only_the_pages_that_show_it(tmp_path, monkeypatch):
    """On Vulkan under display sync the sound's delay follows the speed (design 10.5): a typed speed leaves the
    Video page as it is, its value selected for the next; the Audio page's delay row and the Audio delay page
    show the new delay."""
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        for name, data in (('current-gpu-context', 'winvk'), ('display-fps', 120.0)):
            window._event({'event': 'property-change', 'name': name, 'data': data})
        menu, control = control_of(window)
        control.field.setFocus()
        control.field.selectAll()
        QTest.keyClicks(control.field, '2')
        QTest.keyClick(control.field, K.Key_Return)
        assert window.audio_delay() == 0.05             # the screen's 25 ms, times the speed
        menu.refresh_status()
        assert menu.speed_control is control and control.field.selectedText() == '2×'
        menu.options('delay')
        window.speed.setValue(1.0)
        menu.refresh_status()
        assert any(w.isVisible() and w.text().startswith('+25 ms in total.') for w in menu.body.findChildren(QLabel))
        menu.options('audio')
        window.speed.setValue(2.0)
        menu.refresh_status()
        assert any(w.isVisible() and w.text() == '+50 ms' for w in menu.body.findChildren(QLabel))
    finally:
        window.close()


def youtube_window(tmp_path, monkeypatch):
    QApplication.instance() or QApplication([])     # its own: alone, no earlier test has made one
    from luxacris.app import PlayerWindow
    from luxacris.backend import MpvBackend
    monkeypatch.setattr(MpvBackend, 'start', lambda *_: None)
    window = PlayerWindow(settings=QSettings(str(tmp_path / 'youtube.ini'), QSettings.Format.IniFormat))
    window.shown = []
    monkeypatch.setattr(window, 'show_text', lambda text, *_: window.shown.append(text))
    return window


def test_the_youtube_windows_speed_page_is_the_inline_control(tmp_path, monkeypatch):
    """Its speed box keeps a typed speed's three decimals, its Playback speed page is the inline control on it, and
    the main page's row reads Normal or the speed as the field shows it."""
    window = youtube_window(tmp_path, monkeypatch)
    try:
        speed = window.speed
        assert (speed.minimum(), speed.maximum(), speed.decimals()) == (0.25, 4.0, S.DECIMALS)
        speed.setValue(1.125)
        assert speed.value() == 1.125
        menu = window.settings_menu
        menu.options('speed')
        control = menu.speed_control
        assert menu.page == 'speed' and control.model is speed and control.field.text() == '1.125×'
        control.field.setText('1.35')
        control.apply_field()
        assert speed.value() == 1.35 and ('Playback speed', '1.35×', 'play-speed', 'speed') in menu.main_rows()
        control.plus.click()                         # from a typed value to the next step
        assert speed.value() == 1.4 and control.field.text() == '1.4×'
        speed.setValue(1.0)
        assert ('Playback speed', 'Normal', 'play-speed', 'speed') in menu.main_rows()
    finally:
        window.close()


def test_the_youtube_windows_speed_keys_step_the_inline_controls_steps(tmp_path, monkeypatch):
    """[ and ] walk the steps (from a speed between them to the next one), Backspace is 1×, each said as the local
    player says it; the field follows."""
    window = youtube_window(tmp_path, monkeypatch)
    try:
        window.settings_menu.options('speed')
        window.speed.setValue(1.35)
        for action in ('speed_up', 'speed_up', 'speed_down', 'speed_reset', 'speed_down'):
            window.key_callback(action, None)()
        assert window.shown == ['Speed 1.4×', 'Speed 1.5×', 'Speed 1.4×', 'Speed 1×', 'Speed 0.9×']
        assert window.settings_menu.speed_control.field.text() == '0.9×'
    finally:
        window.close()


def test_the_in_page_speed_page_has_the_sliders_steps():
    """For the browser's in-page menu: one slider over the steps, labelled as the control's, the speed in effect
    picked; a speed between the steps is a step of its own, Custom."""
    page = S.page(1.0)
    assert (page['title'], page['parent'], page['action']) == ('Playback speed', 'main', 'speed')
    [row] = page['rows']
    assert (row['kind'], row['title'], row['value']) == ('slider', 'Playback speed', '1×')
    assert [step['change'] for step in row['steps']] == list(S.STEPS)
    assert [step['label'] for step in row['steps'] if step['label']] == ['0.25', '0.5', '1', '1.5', '2', '4']
    assert [step['change'] for step in row['steps'] if step['checked']] == [1.0]
    [row] = S.page(1.35)['rows']
    custom = [step for step in row['steps'] if 'tip' in step]
    assert row['value'] == '1.35×' and len(row['steps']) == len(S.STEPS) + 1
    assert custom == [{'title': '1.35×', 'label': '', 'change': 1.35, 'checked': True, 'tip': 'Custom'}]
    assert [step['change'] for step in row['steps']][11:14] == [1.3, 1.35, 1.4]
