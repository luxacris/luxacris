# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The local player's Playback speed (design 11.24): an inline control,
the Video block's first entry. A minus button, a slider, a plus button and an editable value.

The slider has STEPS, each the same distance apart (INTERVALS, piecewise linear in the
speed): it snaps to them, and minus and plus walk them. A typed value is kept as typed
(clamped to LOW-HIGH) and sits between two steps; from there plus and minus go to the
next step up or down. The field, the slider and mpv's ``speed`` all follow the player's
``speed`` box (app.py, which keeps SPEED_DECIMALS there, so 1.35 survives). Both desktop players have it (the YouTube
window on its Playback speed page); the browser's in-page menu has the slider's steps (page)."""
import math
import re

from PySide6.QtCore import QRegularExpression, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QRegularExpressionValidator
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QPushButton, QSlider, QVBoxLayout, QWidget

from . import design_tokens as T

STEPS = (0.25, *(round(0.1 * i, 1) for i in range(3, 21)), 2.5, 3.0, 3.5, 4.0)
LOW, HIGH = STEPS[0], STEPS[-1]
INTERVALS = len(STEPS) - 1          # 22: 0.25 → 0.3, 17 of 0.1 to 2.0, then 4 of 0.5
LABELS = (0.25, 0.5, 1.0, 1.5, 2.0, 4.0)   # the only ones shown (2.5, 3 and 3.5 are too cramped)
DECIMALS = 3                         # a typed value keeps up to three decimals
PAGE = 5                             # steps per Page Up / Page Down on the slider
_EPSILON = 1e-9
TITLE = 'Playback speed'
FIELD_NAME = 'Playback speed value'


def clamp(speed):
    """``speed`` within LOW-HIGH."""
    return min(HIGH, max(LOW, float(speed)))


def position(speed):
    """Where ``speed`` (clamped) sits on the slider, in steps from LOW: 0 to INTERVALS,
    a fraction between two steps for an off-step value."""
    speed = clamp(speed)
    for index in range(INTERVALS):
        low, high = STEPS[index], STEPS[index + 1]
        if speed <= high + _EPSILON:
            return index + min(1.0, max(0.0, (speed - low) / (high - low)))
    return float(INTERVALS)


def nearest(place):
    """The step nearest to slider position ``place`` (in steps from LOW, clamped)."""
    return STEPS[min(INTERVALS, max(0, round(place)))]


def step_up(speed, steps=1):
    """``steps`` steps above ``speed``: from an off-step value the next step up is the first."""
    for _ in range(steps):
        speed = next((s for s in STEPS if s > speed + _EPSILON), HIGH)
    return speed


def step_down(speed, steps=1):
    """``steps`` steps below ``speed``: from an off-step value the next step down is the first."""
    for _ in range(steps):
        speed = next((s for s in reversed(STEPS) if s < speed - _EPSILON), LOW)
    return speed


def label_places():
    """[(text, fraction 0-1 of the slider's travel)] of the labels shown."""
    return [(text(label), position(label) / INTERVALS) for label in LABELS]


def text(speed):
    """``1.35``, ``1``, ``0.25``: the value as the field shows it."""
    return f'{round(float(speed), DECIMALS):g}'


# Digits with one decimal separator (point or comma) and up to DECIMALS decimals, then an
# optional × (or x). The field accepts nothing else.
FIELD_PATTERN = rf'\s*\d{{0,3}}([.,]\d{{0,{DECIMALS}}})?\s*[×xX]?\s*'


def parse(typed):
    """A typed value as a speed: kept as typed, clamped to LOW-HIGH; None for no number."""
    typed = (typed or '').strip().rstrip('×xX').strip().replace(',', '.')
    if not re.fullmatch(rf'\d*(\.\d{{0,{DECIMALS}}})?', typed) or not re.search(r'\d', typed):
        return None
    value = float(typed)
    return clamp(round(value, DECIMALS)) if math.isfinite(value) else None


def page(speed):
    """Playback speed for the browser's in-page menu, which has no typed value: {title, parent, action, rows}, its
    one row a step slider over STEPS (labelled at LABELS), a speed between them a step of its own (Custom), the speed
    in effect picked. A pick is the browser's 'speed' action."""
    steps = sorted({*STEPS, round(float(speed), DECIMALS)})
    return {'title': TITLE, 'parent': 'main', 'action': 'speed',
            'rows': [{'kind': 'slider', 'title': TITLE, 'value': f'{text(speed)}×', 'glyph': 'play-speed',
                      'steps': [{'title': f'{text(step)}×', 'label': text(step) if step in LABELS else '',
                                 'change': step, 'checked': abs(step - speed) < _EPSILON,
                                 **({} if step in STEPS else {'tip': 'Custom'})} for step in steps]}]}


class SpeedSlider(QSlider):
    """Snaps to STEPS under the mouse and the keys; shows a typed value between them.
    Its integer range is INTERVALS * RES, so an off-step value sits where it belongs.
    The wheel scrolls the page, not the speed (the Video page scrolls)."""
    RES = 100
    picked = Signal(float)

    def __init__(self, k=1.0, parent=None):
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.k = k
        self.speed = 1.0
        self.setRange(0, INTERVALS * self.RES)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)    # a click does not leave a focus mark
        self.setAccessibleName(TITLE)
        self.setProperty('title', TITLE)          # refresh_values() refocuses it by its title
        self.setProperty('menuStop', True)        # Up and Down stop on it (focus_row)

    def show_speed(self, speed):
        self.speed = speed
        self.blockSignals(True)
        self.setValue(round(position(speed) * self.RES))
        self.blockSignals(False)
        self.setAccessibleDescription(f'{text(speed)}×')

    def inset(self):
        """Half the handle's width (QSlider::handle, 12 px): where LOW and HIGH sit."""
        return max(1, round(6 * self.k))

    def place_at(self, x):
        """Slider position (in steps) at widget x."""
        inset = self.inset()
        return (x - inset) / max(1, self.width() - 2 * inset) * INTERVALS

    def _pick(self, step):
        if abs(step - self.speed) > _EPSILON:
            self.picked.emit(step)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.setSliderDown(True)
            self._pick(nearest(self.place_at(event.position().x())))
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.isSliderDown():
            self._pick(nearest(self.place_at(event.position().x())))
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.isSliderDown():
            self.setSliderDown(False)
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    KEYS = {Qt.Key.Key_Left: lambda s: step_down(s), Qt.Key.Key_Right: lambda s: step_up(s),
            Qt.Key.Key_PageDown: lambda s: step_down(s, PAGE), Qt.Key.Key_PageUp: lambda s: step_up(s, PAGE),
            Qt.Key.Key_Home: lambda s: LOW, Qt.Key.Key_End: lambda s: HIGH}

    def keyPressEvent(self, event):
        move = self.KEYS.get(event.key())
        if move is None:
            super().keyPressEvent(event)
            return
        self._pick(move(self.speed))
        event.accept()

    def wheelEvent(self, event):
        event.ignore()


class SpeedField(QLineEdit):
    """The value field. Escape while a value is typed discards it (the speed in effect comes
    back) and keeps the block open; the next Escape goes back, as everywhere in the menu
    (player_ui.SettingsMenu.keeps_key leaves this field the first one)."""
    discarded = Signal()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and self.isModified():
            self.discarded.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class SpeedScale(QWidget):
    """The labels under the slider, each centred on its step (LABELS)."""

    def __init__(self, slider, k=1.0, parent=None):
        super().__init__(parent)
        self.slider = slider
        self.k = k
        self.setFixedHeight(max(1, round(16 * k)))

    def paintEvent(self, event):
        painter = QPainter(self)
        font = painter.font()
        font.setPixelSize(max(1, round(T.TYPE_CAPTION[0] * self.k)))
        painter.setFont(font)
        painter.setPen(QColor(T.TEXT_SECONDARY))
        metrics = painter.fontMetrics()
        inset = self.slider.inset()
        travel = max(1, self.width() - 2 * inset)
        for label, fraction in label_places():
            width = metrics.horizontalAdvance(label)
            x = round(inset + fraction * travel - width / 2)
            x = min(max(0, x), self.width() - width)     # the end labels stay inside
            painter.drawText(x, metrics.ascent(), label)


class SpeedControl(QWidget):
    """Playback speed on the Video page: its title, then minus, the slider, plus and the
    value field (Enter applies a typed value; leaving the field without Enter puts the
    value in effect back), the labels under the slider. ``model`` is the player's speed box."""

    def __init__(self, model, k=1.0, glyph=None, parent=None):
        from .player_ui import time_font
        super().__init__(parent)
        self.model = model
        self.k = k
        px = lambda value: max(1, round(value * k))
        self.setStyleSheet('background: transparent;')
        self.setAccessibleName(TITLE)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(px(14), px(8), px(12), px(6))
        outer.setSpacing(0)

        heading = QHBoxLayout()
        heading.setSpacing(px(16))
        mark = QLabel()
        mark.setFixedSize(px(24), px(24))
        if glyph is not None:
            mark.setPixmap(glyph.pixmap(px(24), px(24)))
        heading.addWidget(mark)
        title = QLabel(TITLE)
        heading.addWidget(title, 1)
        outer.addLayout(heading)

        line = QHBoxLayout()
        line.setSpacing(px(4))
        self.minus = self._button('minus', 'Slower', px)
        self.slider = SpeedSlider(k)
        self.slider.setFixedHeight(px(28))
        self.slider.setStyleSheet(f'QSlider:focus {{ background: {T.rgba(T.TINT, T.TINT_HOVER)}; }}')   # the rows' focus
        self.plus = self._button('plus', 'Faster', px)
        self.field = SpeedField()
        self.field.setFont(time_font(px(T.TYPE_BODY[0])))
        self.field.setAccessibleName(FIELD_NAME)
        self.field.setProperty('title', FIELD_NAME)
        self.field.setProperty('menuStop', True)
        self.field.setValidator(QRegularExpressionValidator(QRegularExpression(FIELD_PATTERN), self.field))
        self.field.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.field.setFixedWidth(px(72))
        if k != 1:
            self.field.setStyleSheet(f'padding: {px(7)}px; font-size: {px(T.TYPE_BODY[0])}px;')
        column = QVBoxLayout()
        column.setSpacing(0)
        column.setContentsMargins(0, px(6), 0, 0)
        column.addWidget(self.slider)
        self.scale = SpeedScale(self.slider, k)
        column.addWidget(self.scale)
        line.addWidget(self.minus, 0, Qt.AlignmentFlag.AlignTop)
        line.addLayout(column, 1)
        line.addWidget(self.plus, 0, Qt.AlignmentFlag.AlignTop)
        line.addSpacing(px(8))
        line.addWidget(self.field, 0, Qt.AlignmentFlag.AlignTop)
        outer.addLayout(line)

        self.minus.clicked.connect(lambda: self.set_speed(step_down(self.speed())))
        self.plus.clicked.connect(lambda: self.set_speed(step_up(self.speed())))
        self.slider.picked.connect(self.set_speed)
        self.field.returnPressed.connect(self.apply_field)
        self.field.editingFinished.connect(self._left_field)
        self.field.discarded.connect(self._discard_field)
        model.valueChanged.connect(self.show_speed)
        self.show_speed(self.speed())

    def _button(self, name, tip, px):
        from .player_ui import icon
        button = QPushButton()
        button.setIcon(icon(name))
        button.setIconSize(QSize(px(20), px(20)))
        button.setFixedSize(px(40), px(40))
        button.setToolTip(tip)
        button.setAccessibleName(tip)
        # A mouse target: the slider's arrows do the same from the keyboard, so Up and
        # Down need not stop on it (focus_row skips 'noStop').
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        button.setProperty('noStop', True)
        button.setAutoRepeat(True)
        return button

    def speed(self):
        return self.model.value()

    def set_speed(self, speed):
        """Put ``speed`` (clamped) in effect: the model sends it to mpv, then shows it here."""
        speed = clamp(speed)
        if abs(speed - self.model.value()) > _EPSILON:
            self.model.setValue(speed)
        self.show_speed(self.model.value())

    def show_speed(self, speed=None):
        speed = self.model.value() if speed is None else speed
        self.slider.show_speed(speed)
        self.field.setText(f'{text(speed)}×')     # typed without the ×, or with it
        self.field.setModified(False)
        self.minus.setEnabled(speed > LOW + _EPSILON)
        self.plus.setEnabled(speed < HIGH - _EPSILON)

    def apply_field(self):
        """Enter in the field: the typed value, clamped; nothing typed puts the speed back."""
        value = parse(self.field.text())
        if value is None:
            self.show_speed()
        else:
            self.set_speed(value)
        self.field.selectAll()

    def _discard_field(self):
        """Escape while typing: the speed in effect comes back, selected for the next value."""
        self.show_speed()
        self.field.selectAll()

    def _left_field(self):
        """Leaving the field without Enter keeps the speed in effect."""
        if self.field.isModified():
            self.show_speed()

    def editing(self):
        """Whether a value is being typed, or the slider or a button is held (the page must not be rebuilt
        under it)."""
        # The window's own focus child: hasFocus() also needs the window active.
        typing = self.field.window().focusWidget() is self.field and self.field.isModified()
        return typing or self.slider.isSliderDown() or self.minus.isDown() or self.plus.isDown()
