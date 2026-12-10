# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The gear menu's inline step slider (luxacris.step_slider): Motion's Pictures per second."""
import time

import pytest
from PySide6.QtCore import QEvent, QObject, QPoint, Qt
from PySide6.QtGui import QHelpEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import luxacris.step_slider as ss
from luxacris.step_slider import StepScale, StepSlider, StepTrack
from test_motion import playing, youtube_player


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication([])


def steps(*enabled):
    return [{'label': str(rate), 'title': f'{rate} fps', 'checked': rate == 120, 'enabled': on, 'tip': '' if on else 'slow',
             'change': {'motionRate': float(rate)}} for rate, on in zip((40, 60, 120), enabled)]


def at(track, index):
    """Widget x of step ``index``."""
    travel = track.width() - 2 * track.inset()
    return QPoint(round(track.inset() + index / (len(track.steps) - 1) * travel), track.height() // 2)


def test_the_slider_picks_steps_by_key_and_mouse_and_skips_greyed_ones(qapp):
    control = StepSlider('Pictures per second', '120 fps', steps(True, False, True), tip='How many')
    from conftest import background_window
    background_window(control)
    control.resize(400, 80)
    control.show()
    picked = []
    control.picked.connect(picked.append)
    try:
        track = control.findChild(StepTrack)
        assert track.value() == 2 and track.property('menuStop') and track.property('title') == 'Pictures per second'
        assert control.toolTip() == 'How many' and track.accessibleDescription() == '120 fps. Not available: 60 fps: slow'
        QTest.keyClick(track, Qt.Key.Key_Left)          # 60 is greyed: 40 is the next step down
        assert [step['title'] for step in picked] == ['40 fps']
        QTest.keyClick(track, Qt.Key.Key_Right)         # nothing above 120
        QTest.keyClick(track, Qt.Key.Key_End)           # the step in effect: no pick
        assert len(picked) == 1
        # The mouse: the step under the handle shows while it is held, the pick comes on release
        QTest.mousePress(track, Qt.MouseButton.LeftButton, pos=at(track, 0))
        assert control.shown.text() == '40 fps' and len(picked) == 1
        QTest.mouseRelease(track, Qt.MouseButton.LeftButton, pos=at(track, 0))
        assert [step['title'] for step in picked] == ['40 fps', '40 fps']
        # Released over the greyed step: the nearest that can be picked; over the step in effect: nothing
        QTest.mousePress(track, Qt.MouseButton.LeftButton, pos=at(track, 2))
        QTest.mouseRelease(track, Qt.MouseButton.LeftButton, pos=at(track, 2))
        assert len(picked) == 2 and control.shown.text() == '120 fps' and track.value() == 2
        assert control.pick_title('40 fps') and not control.pick_title('60 fps') and not control.pick_title('50 fps')
    finally:
        control.close()


def test_a_click_on_the_greyed_step_in_effect_and_left_with_none_in_effect_change_nothing(qapp):
    from conftest import background_window
    greyed = steps(True, True, False)               # 120 saved but greyed: the handle sits on it
    control = StepSlider('Pictures per second', '120 fps', greyed)
    background_window(control)
    control.resize(400, 80)
    control.show()
    picked = []
    control.picked.connect(picked.append)
    try:
        track = control.track
        QTest.mousePress(track, Qt.MouseButton.LeftButton, pos=at(track, 2))
        assert track.value() == 2 and control.shown.text() == '120 fps'     # held: the step in effect shows
        QTest.mouseRelease(track, Qt.MouseButton.LeftButton, pos=at(track, 2))
        assert picked == [] and track.value() == 2 and control.shown.text() == '120 fps'
        assert 'Not available: 120 fps: slow' in track.accessibleDescription()
    finally:
        control.close()
    none = [dict(step, checked=False) for step in steps(True, True, True)]
    control = StepSlider('Pictures per second', 'Off · capped at 30 fps', none)
    background_window(control)
    control.resize(400, 80)
    control.show()
    control.picked.connect(picked.append)
    try:
        QTest.keyClick(control.track, Qt.Key.Key_Left)
        assert picked == []
        QTest.keyClick(control.track, Qt.Key.Key_Right)
        assert [step['title'] for step in picked] == ['40 fps']
    finally:
        control.close()


def test_one_step_has_no_slider(qapp):
    control = StepSlider('Pictures per second', '120 fps · 0.8×', steps(True)[:1])
    assert control.track is None and control.findChild(StepTrack) is None and control.shown.text() == '120 fps · 0.8×'


def test_the_motion_page_draws_the_slider_and_a_key_sets_the_cap(tmp_path, monkeypatch):
    from conftest import background_window
    window, props, settings = youtube_player(tmp_path, monkeypatch)
    try:
        playing(window)
        window.set_picture({'motion': 'Smooth'})
        menu = window.settings_menu
        background_window(menu)
        menu.options('motion')
        menu.show()
        control = next(w for w in menu.page_widgets(StepSlider))
        assert [step['label'] for step in control.steps] == ['40', '60', '120'] and control.shown.text() == '120 fps · 5×'
        control.track.setFocus()
        QTest.keyClick(control.track, Qt.Key.Key_Left)
        assert float(settings.value('motionRate')) == 60.0 and window.motion_runs.step.rate == 60.0
        # The page was drawn again with the slider focused, on the new step
        control = next(w for w in menu.page_widgets(StepSlider))
        assert menu.focusWidget() is control.track and control.track.value() == 1
        assert control.shown.text() == '60 fps · 2.5×'
        # The menu's own Up and Down move on from it; Left and Right stay the slider's
        assert menu.keeps_key(control.track, Qt.Key.Key_Left) and not menu.keeps_key(control.track, Qt.Key.Key_Up)
    finally:
        window.close()


def pump(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.01)


class Counter(QObject):
    def __init__(self):
        super().__init__()
        self.n = 0

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.ToolTip:
            self.n += 1
        return False


def test_a_greyed_label_says_why_and_other_labels_leave_the_row_tip(qapp, monkeypatch):
    from conftest import background_window
    shown = []

    class FakeTip:
        @staticmethod
        def showText(pos, text, widget=None):
            shown.append(text)

        @staticmethod
        def hideText():
            shown.append(None)

    monkeypatch.setattr(ss, 'QToolTip', FakeTip)
    control = StepSlider('Pictures per second', '120 fps', steps(True, False, True), tip='How many')
    background_window(control)
    control.resize(400, 80)
    control.show()
    try:
        scale = control.findChild(StepScale)
        track = control.track
        assert scale.width() == track.width() and scale.x() == track.x()
        counter = Counter()
        control.installEventFilter(counter)
        for index, want in ((1, 'slow'), (0, None), (2, None)):
            x = at(track, index).x()
            event = QHelpEvent(QEvent.Type.ToolTip, QPoint(x, 5), scale.mapToGlobal(QPoint(x, 5)))
            QApplication.sendEvent(scale, event)
            assert shown[-1] == want, (index, shown)
        # over a step without a tip, the event goes on to the row (its own tooltip)
        assert counter.n == 2, counter.n
    finally:
        control.close()


def test_the_open_page_waits_once_while_the_handle_is_held(qapp):
    from conftest import background_window
    from luxacris.player_ui import SettingsMenu
    control = StepSlider('Pictures per second', '120 fps', steps(True, True, True))
    background_window(control)
    control.resize(400, 80)
    control.show()
    calls = {'refresh': 0, 'rebuild': 0}

    class Fake(QObject):
        _picture_pending = False
        _picture_shown = 'old'
        page = 'motion'
        speed_control = None
        editing = SettingsMenu.editing      # a slider held or a value typed (the speed's control: none here)

        def isVisible(self):
            return True

        def picture_view(self, page):
            return 'new'

        def page_widgets(self, kind):
            return [control]

        def refresh_picture(self):
            SettingsMenu.refresh_picture(self)

        def _refresh_picture(self):
            calls['refresh'] += 1
            SettingsMenu._refresh_picture(self)

        def focusWidget(self):
            return None

        def focus_stops(self):
            return []

        class scroll:
            @staticmethod
            def verticalScrollBar():
                class B:
                    def value(self):
                        return 0
                return B()

        def options(self, page):
            calls['rebuild'] += 1
            self._picture_shown = 'new'

        main = options

        def keep_scroll(self, value):
            pass

    fake = Fake()
    try:
        control.track.setSliderDown(True)
        fake.refresh_picture()
        pump(0.5)
        for _ in range(5):          # status updates while held: each may start its own chain
            fake.refresh_picture()
            pump(0.25)
        held = calls['refresh']
        assert calls['rebuild'] == 0
        r0 = calls['refresh']
        pump(1.0)
        rate = calls['refresh'] - r0
        assert rate <= 6, (held, rate)       # one 200 ms wait, not one per update
        control.track.setSliderDown(False)
        pump(0.6)
        r1 = calls['refresh']
        pump(1.0)
        assert calls['rebuild'] == 1 and calls['refresh'] == r1
    finally:
        control.close()


def test_held_over_a_greyed_step_next_to_the_step_in_effect_shows_its_whole_value(qapp):
    from conftest import background_window
    control = StepSlider('Pictures per second', '120 fps · 2×', steps(False, False, True))
    background_window(control)
    control.resize(400, 80)
    control.show()
    try:
        track = control.track
        QTest.mousePress(track, Qt.MouseButton.LeftButton, pos=at(track, 1))    # 60 greyed: 120 is the nearest
        assert control.shown.text() == '120 fps · 2×' and track.value() == 2
        QTest.mouseRelease(track, Qt.MouseButton.LeftButton, pos=at(track, 1))
    finally:
        control.close()


def white_steps(chosen=203):
    return [{'label': label, 'title': f'{nits} nits', 'checked': nits == chosen, 'enabled': True, 'tip': tip,
             'change': {'sdr_white': nits}}
            for label, nits, tip in (('Windows', 160, 'Windows'), ('203', 203, ''), ('250', 250, ''), ('300', 300, ''))]


def test_a_repick_row_sends_the_step_in_effect_too(qapp):
    """White level and Expansion peak: picked again, the level kept also picks the mode that uses it."""
    from conftest import background_window
    for repick in (False, True):
        control = StepSlider('White level', '203 nits', white_steps(), repick=repick)
        background_window(control)
        control.resize(400, 80)
        control.show()
        picked = []
        control.picked.connect(picked.append)
        try:
            track = control.track
            QTest.keyClick(track, Qt.Key.Key_Return)
            QTest.mousePress(track, Qt.MouseButton.LeftButton, pos=at(track, 1))
            QTest.mouseRelease(track, Qt.MouseButton.LeftButton, pos=at(track, 1))
            assert control.pick_title('203 nits')
            assert [step['title'] for step in picked] == (['203 nits'] * 3 if repick else [])
            QTest.keyClick(track, Qt.Key.Key_Right)          # another step: sent either way
            assert picked[-1]['title'] == '250 nits'
            sent = len(picked)                                # other buttons neither move nor pick
            QTest.mouseClick(track, Qt.MouseButton.MiddleButton, pos=at(track, 3))
            QTest.mouseClick(track, Qt.MouseButton.RightButton, pos=at(track, 1))
            assert len(picked) == sent and track.value() == 1
        finally:
            control.close()


def test_the_step_in_effect_says_its_tip(qapp):
    control = StepSlider('White level', '160 nits', white_steps(chosen=160))
    try:
        assert control.track.accessibleDescription() == '160 nits · Windows'
    finally:
        control.close()


@pytest.mark.parametrize('k', [1.0, 1.5, 2.0, 3.0])
def test_the_labels_never_overlap(qapp, k):
    """At a large scale a middle label that would touch another is left out; the ends always show."""
    from conftest import background_window
    from PySide6.QtGui import QFont, QFontMetrics
    control = StepSlider('Brightness in HDR', '203 nits', white_steps() + [
        {'label': '100', 'title': '100 nits', 'checked': False, 'enabled': True, 'tip': '', 'change': {}}], k)
    background_window(control)
    control.resize(round(300 * k), round(80 * k))
    control.show()
    try:
        scale = control.findChild(StepScale)
        font = QFont(scale.font())
        font.setPixelSize(max(1, round(ss.T.TYPE_CAPTION[0] * k)))
        metrics = QFontMetrics(font)
        placed = scale.placed(metrics)
        spans = sorted((x, x + metrics.horizontalAdvance(label)) for _, x, label in placed)
        assert all(right < left for (_, right), (left, _) in zip(spans, spans[1:])), spans
        assert {placed[0][0], placed[-1][0]} == {0, len(control.steps) - 1}
        assert all(0 <= x and x + metrics.horizontalAdvance(label) <= scale.width() for _, x, label in placed)
    finally:
        control.close()


def test_a_step_without_a_label_takes_no_place(qapp):
    """The levels label a few of their many steps: the others leave room for them (Brightness: 41 steps)."""
    from conftest import background_window
    from PySide6.QtGui import QFont, QFontMetrics
    steps = [{'label': f'{v}' if v in (-20, 0, 20) else '', 'title': f'{v}', 'checked': v == 0, 'enabled': True,
              'tip': '', 'change': {'brightness': v}} for v in range(-20, 21)]
    control = StepSlider('Brightness', '0', steps)
    background_window(control)
    control.resize(300, 80)
    control.show()
    try:
        scale = control.findChild(StepScale)
        font = QFont(scale.font())
        font.setPixelSize(ss.T.TYPE_CAPTION[0])
        assert [index for index, _, _ in scale.placed(QFontMetrics(font))] == [0, 20, 40]
    finally:
        control.close()
