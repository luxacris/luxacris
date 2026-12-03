# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The Rescale pipeline editor window (docs/local-player-design.md 11.18): both desktop players open it
from the Rescale row's arrow in the gear menu. It shows the bands as a picture with the band this
video is in, the live line ("This video: 1.8× → Double, then Downscale") and every choice of the
model (rescale_pipeline), each change applied at once through PlayerWindow.change_rescale. A choice
that cannot run now is shown disabled, with its reason in a line below it; nothing is changed in its
place."""
import math

from PySide6.QtCore import QLocale, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QStandardItemModel
from PySide6.QtWidgets import (QComboBox, QDialog, QDoubleSpinBox, QGridLayout, QHBoxLayout, QLabel,
                               QPushButton, QVBoxLayout, QWidget)

from . import design_tokens as T
from . import rescale_pipeline as RP
from .player_ui import STYLE, MessageLabel, time_font

EDITOR_STYLE = STYLE + f"""
QDialog {{ background: {T.SURFACE_BASE}; }}
QLabel#group {{ color: {T.TEXT_SECONDARY}; font-size: {T.TYPE_CAPTION[0]}px; font-weight: 600; padding: 12px 0 2px 0; }}
QLabel#muted {{ color: {T.TEXT_SECONDARY}; font-size: {T.TYPE_CAPTION[0]}px; }}
QLabel#live {{ color: {T.TEXT_PRIMARY}; padding: 4px 0; }}
QDoubleSpinBox:disabled, QComboBox:disabled {{ color: {T.TEXT_DISABLED}; }}
"""
# The band picture: each band an equal share of the width (the bands are what matters, not the scale),
# with its bounds below it; the band this video is in is selected, and a beam-yellow mark shows where.
BAND_HEIGHT = 56
OFF_VALUE = round(RP.GATE_MIN - RP.GATE_STEP, 2)     # the spin box's Off (its special value)
AXIS_HEIGHT = 20
MARK = 8


class GateSpinBox(QDoubleSpinBox):
    """Double from: a step (arrow keys, the arrows, Page Up/Down, the wheel) skips the thresholds the
    other choices refuse and lands on the next one that can run in that direction, Off included
    (with Mitchell below 1x, one step down from 2x is Off). Where none can run it stays. `allowed`
    takes a threshold (None for Off) and says whether it can run. A typed value is not skipped: one
    that cannot run is refused, said, and the box shows what runs."""

    def __init__(self, allowed, parent=None):
        super().__init__(parent)
        self.allowed = allowed

    def stepBy(self, steps):
        if not steps:
            return
        step = self.singleStep() if steps > 0 else -self.singleStep()
        value = self.value()
        for _ in range(abs(steps)):
            candidate = value
            while True:
                candidate = round(candidate + step, 2)
                if not self.minimum() - 1e-9 <= candidate <= self.maximum() + 1e-9:
                    candidate = None
                    break
                if self.allowed(None if candidate < RP.GATE_MIN - RP.GATE_STEP / 2 else RP.snap_gate(candidate)):
                    break
            if candidate is None:
                break
            value = candidate
        if value != self.value():
            self.setValue(value)
            self.selectAll()


class BandPicture(QWidget):
    """The bands of a policy (rescale_pipeline.segments) side by side, the current one selected."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.segments, self.current, self.marker = [], None, None
        self.setMinimumHeight(MARK + BAND_HEIGHT + AXIS_HEIGHT + 4)

    def set_bands(self, segments, current=None, marker=None, text=''):
        """`marker`: where this video sits inside the current band, 0 to 1 (None: no mark)."""
        self.segments, self.current, self.marker = list(segments), current, marker
        self.setAccessibleName('Rescale bands')
        self.setAccessibleDescription(' · '.join(f'{s.title}: {s.chain}' for s in self.segments)
                                      + (f'. {text}' if text else ''))
        self.update()

    def paintEvent(self, _event):
        if not self.segments:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        width = self.width() - 2
        share = width / len(self.segments)
        top = MARK + 2
        caption = time_font(T.TYPE_CAPTION[0])
        for index, segment in enumerate(self.segments):
            rect = QRectF(1 + index * share, top, share, BAND_HEIGHT)
            current = index == self.current
            painter.setPen(QPen(QColor(T.ACCENT if current else T.BORDER_CONTROL), 2 if current else 1))
            painter.setBrush(QColor(T.SELECTION if current else T.SURFACE_OVERLAY))
            painter.drawRoundedRect(rect.adjusted(2, 1, -2, -1), 4, 4)
            painter.setPen(QColor(T.TEXT_PRIMARY))
            painter.setFont(self.font())
            label = segment.chain.replace(' → ', ' →\n')
            painter.drawText(rect.adjusted(6, 4, -6, -4), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                             label)
        # the bounds under the band edges
        painter.setFont(caption)
        painter.setPen(QColor(T.TEXT_SECONDARY))
        axis = QRectF(0, top + BAND_HEIGHT + 2, 0, AXIS_HEIGHT)
        for index, segment in enumerate(self.segments[:-1]):
            x = 1 + (index + 1) * share
            painter.drawText(axis.adjusted(x - 30, 0, x + 30, 0), Qt.AlignmentFlag.AlignCenter,
                             RP.gate_text(segment.high))
        if self.current is not None and self.marker is not None:
            x = 1 + (self.current + min(max(self.marker, 0.04), 0.96)) * share
            path = QPainterPath()
            path.moveTo(x - MARK, 0)
            path.lineTo(x + MARK, 0)
            path.lineTo(x, MARK + 2)
            path.closeSubpath()
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(T.ACCENT))
            painter.drawPath(path)
        painter.end()


def marker_position(policy, scale, band):
    """Where this picture's enlargement (both axes: the smaller) sits inside band `band`, 0 to 1, on a
    log scale; an open band is drawn as one doubling wide, the lowest from 0.5×."""
    if scale is None or band is None:
        return None
    ratio = min(shown / size for shown, size in zip(scale.shown, scale.source))
    segment = RP.segments(policy)[band]
    low = segment.low if segment.low > 0 else segment.high / 2
    high = segment.high if segment.high != math.inf else low * 2
    if ratio <= 0 or high <= low:
        return 0.5
    return (math.log(max(ratio, 1e-6)) - math.log(low)) / (math.log(high) - math.log(low))


class PipelineEditor(QDialog):
    """The editor window. `player`: a PlayerWindow (rescale_policy, change_rescale, pipeline_state)."""
    REFRESH_MS = 500    # the live line follows the window and the video while it is open

    def __init__(self, player):
        super().__init__(player)
        self.player = player
        self.setWindowTitle(RP.PAGE_TITLES['pipeline'])
        self.setStyleSheet(EDITOR_STYLE)
        self.setMinimumWidth(560)
        self._shown = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 16, 20, 16)
        outer.setSpacing(6)
        self.picture = BandPicture()
        outer.addWidget(self.picture)
        self.live = QLabel()
        self.live.setObjectName('live')
        self.live.setFont(time_font())
        self.live.setWordWrap(True)
        outer.addWidget(self.live)

        # one grid for both groups, so every control starts in the same column
        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(1, 1)
        outer.addLayout(grid)
        grid.addWidget(self._group('Bands'), 0, 0, 1, 2)
        # Double from: one step below GATE_MIN is Off (as the browser's page and the summary name it)
        self.gate = GateSpinBox(self._gate_allowed)
        self.gate.setFont(time_font())
        self.gate.setLocale(QLocale.c())     # 1.60×, as every ratio in the menus is written
        self.gate.setRange(OFF_VALUE, RP.GATE_MAX)
        self.gate.setSingleStep(RP.GATE_STEP)
        self.gate.setDecimals(2)
        self.gate.setSuffix('×')
        self.gate.setSpecialValueText(RP.OFF)
        self.gate.setAccessibleName('Double from')
        self.gate.setKeyboardTracking(False)
        self.gate_title = QLabel('Double from')
        grid.addWidget(self.gate_title, 1, 0)
        grid.addWidget(self.gate, 1, 1)
        self.gate_reason = self._muted()
        grid.addWidget(self.gate_reason, 2, 1)
        self.shrink_title, self.shrink = QLabel(), self._combo('Below 1×')
        grid.addWidget(self.shrink_title, 3, 0)
        grid.addWidget(self.shrink, 3, 1)
        self.shrink_reason = self._muted()
        grid.addWidget(self.shrink_reason, 4, 1)
        self.enlarge_title, self.enlarge = QLabel(), self._combo('From 1×')
        self.enlarge_title.setFont(time_font())
        grid.addWidget(self.enlarge_title, 5, 0)
        grid.addWidget(self.enlarge, 5, 1)
        self.enlarge_reason = self._muted()
        grid.addWidget(self.enlarge_reason, 6, 1)
        # Double's bands: what runs there follows from Double's 2× (no choice)
        self.double_bands = []
        for row in (7, 8):
            title, chain = QLabel(), QLabel()
            title.setFont(time_font())
            grid.addWidget(title, row, 0)
            grid.addWidget(chain, row, 1)
            self.double_bands.append((title, chain))
        self.factor = self._muted(RP.FACTOR_NOTE)
        grid.addWidget(self.factor, 9, 1)

        grid.addWidget(self._group('Chroma and Double'), 10, 0, 1, 2)
        self.chroma = self._combo('Chroma upscaler')
        grid.addWidget(QLabel('Chroma upscaler'), 11, 0)
        grid.addWidget(self.chroma, 11, 1)
        self.chroma_reason = self._muted()      # why Chroma, chosen, is off for this video
        grid.addWidget(self.chroma_reason, 12, 1)
        self.double = self._combo('Double model')
        grid.addWidget(QLabel('Double model'), 13, 0)
        grid.addWidget(self.double, 13, 1)
        self.double_reason = self._muted()
        grid.addWidget(self.double_reason, 14, 1)
        self.notes = QVBoxLayout()
        outer.addLayout(self.notes)
        self._note_labels = []
        outer.addStretch()

        # each sub-layout is attached before it is filled: addLayout() of a filled one wraps its items,
        # and those wrappers outlive the items (tests/test_local_player.py)
        buttons = QHBoxLayout()
        outer.addLayout(buttons)
        self.reset_button = QPushButton('Reset to defaults')
        self.reset_button.clicked.connect(lambda: self._change('reset'))
        buttons.addWidget(self.reset_button)
        buttons.addStretch()
        self.close_button = QPushButton('Close')
        self.close_button.setObjectName('primary')
        self.close_button.clicked.connect(self.close)
        buttons.addWidget(self.close_button)
        # No default button: Enter in a field commits that field (Double from) and never presses Reset
        # or Close, which a dialog otherwise makes the default once it is shown.
        for button in (self.reset_button, self.close_button):
            button.setAutoDefault(False)
            button.setDefault(False)

        # a threshold typed or stepped is applied once it settles (each one writes Double's shader)
        self._gate_timer = QTimer(self, singleShot=True, interval=400)
        self._gate_timer.timeout.connect(self._gate_settled)
        self.gate.valueChanged.connect(lambda _: self._gate_timer.start())
        self.gate.editingFinished.connect(self._gate_entered)       # Enter or leaving the field: at once
        # activated: the viewer's choice, the current one included (it clears the note on a saved chroma that gave way)
        for combo, key in ((self.shrink, 'shrink'), (self.enlarge, 'enlarge'), (self.chroma, 'chroma'),
                           (self.double, 'double')):
            combo.activated.connect(lambda _index, combo=combo, key=key: self._chosen(combo, key))
        self._timer = QTimer(self, interval=self.REFRESH_MS)
        self._timer.timeout.connect(self.refresh)
        self.refresh()

    # ------------------------------------------------------------ building blocks
    @staticmethod
    def _group(text):
        label = QLabel(text)
        label.setObjectName('group')
        return label

    @staticmethod
    def _muted(text=''):
        label = QLabel(text)
        label.setObjectName('muted')
        label.setWordWrap(True)
        return label

    @staticmethod
    def _combo(name):
        combo = QComboBox()
        combo.setModel(QStandardItemModel(combo))
        combo.setAccessibleName(name)
        return combo

    @staticmethod
    def _fill(combo, options, current):
        """Options (rescale_pipeline.Option) into `combo`, those with a reason disabled with it as their
        tooltip; returns the lines below it (rescale_pipeline.explanations: each reason once)."""
        combo.blockSignals(True)
        model = combo.model()
        model.clear()
        for option in options:
            combo.addItem(option.label, option.value)
            item = model.item(model.rowCount() - 1)
            if option.reason:
                item.setEnabled(False)
            if option.reason or option.note:
                item.setToolTip(option.reason or option.note)
            if option.value == current:
                combo.setCurrentIndex(model.rowCount() - 1)
        combo.blockSignals(False)
        reasons, notes = RP.explanations(options)
        return reasons + notes

    # ------------------------------------------------------------ what it shows
    def refresh(self):
        """Show the player's policy and what runs now; only what changed is redrawn."""
        p = self.player
        policy, state = p.rescale_policy, p.pipeline_state()
        shown = (policy, repr(state), repr(p.scale_state))
        if shown == self._shown:
            return
        self._shown = shown
        f = RP.fields(policy)
        segments = RP.segments(policy)
        band = state.get('band')
        self.picture.set_bands(segments, band, marker_position(policy, p.scale_state if p.video_params else None,
                                                               band), state.get('video', ''))
        self.live.setText(state.get('video', ''))
        # Double from: a threshold, or Off (the spin box's lowest value)
        never = f.double_from == math.inf
        if not self._gate_timer.isActive():     # a threshold being stepped is not reset under the viewer
            self.gate.blockSignals(True)
            self.gate.setValue(OFF_VALUE if never else f.double_from)
            self.gate.blockSignals(False)
        self._lines(self.gate_reason, RP.explanations(RP.options(policy, 'double_from'))[0])
        # the bands without Double: a step or mpv's scaler
        self.shrink_title.setText(segments[0].title)
        self._lines(self.shrink_reason, self._fill(self.shrink, RP.options(policy, 'shrink'), f.shrink))
        self.enlarge_title.setText(segments[1].title)
        self._lines(self.enlarge_reason, self._fill(self.enlarge, RP.options(policy, 'enlarge'), f.enlarge))
        for (title, chain), segment in zip(self.double_bands, segments[2:] + [None] * 2):
            title.setVisible(segment is not None)
            chain.setVisible(segment is not None)
            if segment is not None:
                title.setText(segment.title)
                chain.setText(segment.chain)
        self.factor.setVisible(not never)
        self._fill(self.chroma, RP.options(policy, 'chroma'), f.chroma)
        self._lines(self.chroma_reason, RP.chroma_off_lines(state))
        self._lines(self.double_reason,
                    self._fill(self.double, RP.options(policy, 'double', state.get('doubleMax', '')), f.double))
        self.reset_button.setEnabled(policy != RP.RescalePolicy())
        for label in self._note_labels:     # hidden at once: out of the layout it would show at the top left
            self.notes.removeWidget(label)
            label.hide()
            label.deleteLater()
        self._note_labels = [MessageLabel('info', text, margins=(32, 6, 6, 6), icon_x=4)
                             for text in state.get('notes', ())]
        for label in self._note_labels:
            self.notes.addWidget(label)

    @staticmethod
    def _lines(label, lines):
        label.setText('\n'.join(lines))
        label.setVisible(bool(lines))

    # ------------------------------------------------------------ changes
    def _change(self, key, value=None):
        if key != 'double_from' and self._gate_timer.isActive():
            self._gate_entered()        # a threshold still settling goes first, not lost
        self._gate_timer.stop()
        try:
            self.player.change_rescale(key, value)
        except ValueError:
            pass        # refused (said in the Playback log); the window shows what runs
        self._shown = None
        self.refresh()

    def _chosen(self, combo, key):
        self._change(key, combo.currentData())

    def gate_value(self):
        """The threshold the spin box shows: None for Off, else snapped to the step."""
        value = self.gate.value()
        return None if value < RP.GATE_MIN - RP.GATE_STEP / 2 else RP.snap_gate(value)

    def _gate_allowed(self, value):
        """Whether Double from `value` (None: Off) can run with the other choices as they are."""
        try:
            RP.change(self.player.rescale_policy, 'double_from', value)
        except ValueError:
            return False
        return True

    def _gate_settled(self):
        value = self.gate_value()
        if (math.inf if value is None else value) != self.player.rescale_policy.double_above:
            self._change('double_from', value)
        elif self.gate.value() != (OFF_VALUE if value is None else value):
            self._shown = None      # typed off the step: show the step it snapped to
            self.refresh()

    def _gate_entered(self):
        self._gate_timer.stop()
        self._gate_settled()

    # ------------------------------------------------------------ open / closed
    def showEvent(self, event):
        self._shown = None
        self.refresh()
        self._timer.start()
        super().showEvent(event)

    def hideEvent(self, event):
        self._timer.stop()
        if self._gate_timer.isActive():     # a threshold still settling is applied, not lost
            self._gate_timer.stop()
            self._gate_settled()
        super().hideEvent(event)
