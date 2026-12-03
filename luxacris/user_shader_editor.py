# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The Your shaders window (design 11.32): both desktop players open it from Post-processing ▸ Your shaders.
A row per shader of the user's own, in the order they run within a placement: its switch, its name, its
placement (Source, Doubler · in place of Double, After scaling, Output) and what it does now (on, being
checked on this GPU, or off with the reason). Add…, Remove, Move up, Move down and Check again act on the
list; every change applies at once (PlayerWindow.apply_picture) and is saved. The selected shader's
parameters (//!PARAM numbers) are set below the list and run with Apply values; Reset to defaults goes back
to the file's own. The model is user_shader_player.YourShaders; nothing here decides what runs."""
import math
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

from PySide6.QtCore import QLocale, Qt
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog,
                               QGridLayout, QHBoxLayout, QHeaderView, QLabel, QPushButton, QSpinBox, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from . import user_shaders as us
from .pipeline_editor import EDITOR_STYLE
from .player_ui import time_font

TITLE = 'Your shaders'
INTRO = ('mpv shaders of your own (.glsl, .hook). Each runs at its placement, in this order, after a check on '
         'this GPU; one that cannot run stays off and says why.')
EMPTY = 'No shaders of your own yet. Add… picks mpv shader files.'
COLUMNS = ('On', 'Shader', 'Placement', 'Now')
PARAMS_TITLE = 'Parameters'
PARAMS_NOTE = 'Changed values run once checked on this GPU.'
DEFAULTS = 'Reset to defaults'
SPIN_LIMIT = 1e9            # a float box's own bounds (a parameter without bounds: from -1e9 to 1e9 here)
MAX_DECIMALS = 10           # a float box's decimals at most
INT_LIMITS = (-2 ** 31, 2 ** 31 - 1)    # an integer box's own bounds (an unsigned parameter's top is not reached)
TOO_FINE = 'too fine to set here: edit the file'
TOO_LARGE = 'too large to set here: edit the file'


def _places(value):
    """The decimals of `value` in its shortest form (the form the text that runs writes, value_text)."""
    return max(0, -Decimal(repr(float(value))).as_tuple().exponent)


def _inward(value, places, up):
    """`value` rounded to `places` decimals towards the inside of its range (`up` for a minimum)."""
    step = Decimal(1).scaleb(-places)
    return float(Decimal(repr(float(value))).quantize(step, rounding=ROUND_CEILING if up else ROUND_FLOOR))


def box_range(kind, default, low, high):
    """((decimals, minimum, maximum), '') of a parameter's box: the decimals its default and bounds need
    (float: 2 to MAX_DECIMALS; integers 0), its bounds within the box's own (a bound with more decimals
    rounded inwards); or (None, why) when the box cannot hold its default exactly: it is fixed, as written.
    A box shows every decimal it holds, so bounds of 1/3 and 2/3 show a default 0.5 as 0.5000000000: fewer
    decimals would round a bound past the file's."""
    if kind == 'float':
        if abs(default) > SPIN_LIMIT:
            return None, TOO_LARGE
        if _places(default) > MAX_DECIMALS:
            return None, TOO_FINE
        places = max(2, _places(default), *(min(MAX_DECIMALS, _places(b)) for b in (low, high) if math.isfinite(b)))
        lo = -SPIN_LIMIT if low < -SPIN_LIMIT else _inward(low, places, True)
        hi = SPIN_LIMIT if high > SPIN_LIMIT else _inward(high, places, False)
        return (places, lo, hi), ''
    if not INT_LIMITS[0] <= default <= INT_LIMITS[1]:
        return None, TOO_LARGE
    return (0, max(low, INT_LIMITS[0]), min(high, INT_LIMITS[1])), ''


def box_step(default, low, high, places):
    """A float box's arrow step: the order of a twentieth of its range; without both bounds a tenth of its
    default's order (0.1 for 0); never finer than the box's decimals."""
    span = high - low
    if math.isfinite(span) and span > 0:
        step = 10 ** math.floor(math.log10(span / 20))
    elif default:
        step = 10 ** math.floor(math.log10(abs(default))) / 10
    else:
        step = 0.1
    return max(step, 10 ** -places)


def status_text(state):
    """The Now column: 'On', 'On · not measured', 'Off', 'Checking on this GPU…', 'Off · <why>'."""
    if state is None:
        return ''
    if state.runs:
        unmeasured = state.verdict is not None and not state.verdict.size     # it runs: its verdict passed
        return 'On · not measured' if unmeasured else 'On'
    if not state.wanted:
        return 'Off'
    if state.waiting and state.why == us.CHECKING:
        return 'Checking on this GPU…'
    return ('Waiting · ' if state.waiting else 'Off · ') + state.why


def check_text(state):
    """The selected shader's check on this GPU, under its line: 'Checked on this GPU at 2160p → 1080p: first
    frame 0.2 s, 0.38 s the first time, 0.05 ms a frame'; where nothing was measured, why ('Checked on this
    GPU: its passes did not run …', 'Checked on this GPU at 2160p → 1080p: mpv stopped …'); '' before a
    verdict."""
    verdict = state.verdict if state is not None else None
    if verdict is None:
        return ''
    said = us.measured_text(verdict) or verdict.why
    return 'Checked on this GPU' + (f' at {verdict.size}' if verdict.size else '') + (f': {said}' if said else '')


class ShaderEditor(QDialog):
    """The window. `player`: a PlayerWindow with `your_shaders` (user_shader_player.YourShaders)."""

    def __init__(self, player):
        super().__init__(player)
        self.player = player
        self.model = player.your_shaders
        self.setWindowTitle(TITLE)
        self.setStyleSheet(EDITOR_STYLE)
        self.setMinimumWidth(720)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 16, 20, 16)
        outer.setSpacing(8)
        intro = QLabel(INTRO)
        intro.setObjectName('muted')
        intro.setWordWrap(True)
        outer.addWidget(intro)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.setAccessibleName(TITLE)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setWordWrap(True)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.table.itemSelectionChanged.connect(self._selection)
        outer.addWidget(self.table, 1)
        self.empty = QLabel(EMPTY)
        self.empty.setObjectName('muted')
        outer.addWidget(self.empty)
        self.detail = QLabel()
        self.detail.setObjectName('muted')
        self.detail.setWordWrap(True)
        self.detail.setTextFormat(Qt.TextFormat.PlainText)
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        outer.addWidget(self.detail)
        self.params = QWidget()
        self.params.setAccessibleName(PARAMS_TITLE)
        box = QVBoxLayout(self.params)
        box.setContentsMargins(0, 4, 0, 0)
        box.setSpacing(6)
        title = QLabel(PARAMS_TITLE)
        box.addWidget(title)
        self.params_grid = QGridLayout()
        self.params_grid.setHorizontalSpacing(12)
        box.addLayout(self.params_grid)
        self.params_note = QLabel()
        self.params_note.setObjectName('muted')
        self.params_note.setWordWrap(True)
        self.params_note.setTextFormat(Qt.TextFormat.PlainText)
        box.addWidget(self.params_note)
        row = QHBoxLayout()
        box.addLayout(row)
        self.apply_values_button = self._button(row, 'Apply values', self.apply_values)
        self.defaults_button = self._button(row, DEFAULTS, self.default_values)
        row.addStretch()
        outer.addWidget(self.params)
        self._fields = []           # [(Param, kind, box, value shown)] of the selected shader's that can be set
        self._ignored = set()       # its values set that cannot run (said under the boxes)
        self._params_shown = False  # what the panel shows: (path, key, values), None for nothing, False not built
        self.refused = QLabel()
        self.refused.setObjectName('muted')
        self.refused.setWordWrap(True)
        self.refused.setTextFormat(Qt.TextFormat.PlainText)
        outer.addWidget(self.refused)
        buttons = QHBoxLayout()
        outer.addLayout(buttons)
        self.add_button = self._button(buttons, "Add…", self.add_files)
        self.remove_button = self._button(buttons, "Remove", self.remove_selected)
        self.up_button = self._button(buttons, 'Move up', lambda: self.move_selected(-1))
        self.down_button = self._button(buttons, 'Move down', lambda: self.move_selected(1))
        self.check_button = self._button(buttons, 'Check again', self.check_again)
        buttons.addStretch()
        self.close_button = self._button(buttons, 'Close', self.close)
        self._shown = None
        self.model.changed.connect(self.refresh)
        self.refresh()

    @staticmethod
    def _button(layout, text, slot):
        button = QPushButton(text)
        button.setAutoDefault(False)
        button.clicked.connect(lambda _=False: slot())
        layout.addWidget(button)
        return button

    def selected(self):
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        return rows[0].row() if rows else None

    def refresh(self):
        """Show the list and what each shader does now; only what changed is redrawn."""
        entries = self.model.entries
        states = {s.entry.path: s for s in self.model.states}
        shown = [(e.path, e.placement, e.on, status_text(states.get(e.path))) for e in entries]
        if shown == self._shown:
            self._selection()       # the detail and the parameters (values set may have changed)
            return
        keep = self.selected()
        self._shown = shown
        self.table.setRowCount(len(entries))
        for row, entry in enumerate(entries):
            switch = QCheckBox()
            switch.setChecked(entry.on)
            switch.setAccessibleName(f'{entry.name} on')
            switch.toggled.connect(lambda on, row=row: self.model.set_on(row, on))
            self.table.setCellWidget(row, 0, switch)
            name = QTableWidgetItem(entry.name)
            name.setToolTip(entry.path)
            self.table.setItem(row, 1, name)
            combo = QComboBox()
            combo.setAccessibleName(f'{entry.name} placement')
            for placement in us.PLACEMENTS:
                combo.addItem(us.PLACEMENT_NAMES[placement], placement)
            combo.setCurrentIndex(us.PLACEMENTS.index(entry.placement))
            combo.currentIndexChanged.connect(
                lambda i, row=row, combo=combo: self.model.set_placement(row, combo.itemData(i)))
            self.table.setCellWidget(row, 2, combo)
            now = QTableWidgetItem(status_text(states.get(entry.path)))
            now.setToolTip(now.text())
            self.table.setItem(row, 3, now)
        self.table.resizeRowsToContents()
        self.table.setVisible(bool(entries))
        self.empty.setVisible(not entries)
        if keep is not None and keep < len(entries):
            self.table.selectRow(keep)
        self._selection()

    def _selection(self):
        row = self.selected()
        entries = self.model.entries
        if row is None or row >= len(entries):
            self.detail.setText('')
        else:
            state = next((s for s in self.model.states if s.entry.path == entries[row].path), None)
            self.detail.setText('\n'.join(line for line in (entries[row].path, status_text(state), check_text(state))
                                           if line))
        self._show_params(None if row is None or row >= len(entries) else entries[row])
        self._buttons()

    # ----------------------------------------------------------------------------------- parameters
    def _show_params(self, entry):
        """The selected shader's //!PARAM numbers, each with its value (the one set, else the file's default)
        and its range; built again only when the shader, its file's text or its values changed, so a value
        being typed stays."""
        text, shader = self.model.read(entry.path) if entry is not None else (None, None)
        params = shader.params if text is not None else ()
        shown = (entry.path, shader.key, dict(entry.params)) if params else None
        if shown == self._params_shown:
            self._param_buttons()
            return
        self._params_shown = shown
        while self.params_grid.count():
            widget = self.params_grid.takeAt(0).widget()
            if widget is not None:
                widget.deleteLater()
        self._fields = []
        self.params.setVisible(bool(params))
        if not params:
            return
        ignored = dict(us.with_values(text, shader, entry.params)[3])
        self._ignored = set(ignored)
        for i, param in enumerate(params):
            label = QLabel(param.desc or param.name)
            label.setToolTip(f'//!PARAM {param.name}')
            self.params_grid.addWidget(label, i, 0)
            found, why = us.param_range(param)
            kind = us.param_kind(param)
            spec, why = box_range(kind, *found) if found is not None else (None, why)
            if spec is None:
                fixed = QLabel(f'{param.default.splitlines()[0] if param.default else ""} · {why}'.strip(' ·'))
                fixed.setObjectName('muted')
                self.params_grid.addWidget(fixed, i, 1, 1, 2)
                continue
            default, low, high = found
            box = self._box(kind, spec, default, low, high)
            box.setAccessibleName(label.text())
            label.setBuddy(box)
            value = default
            if param.name in entry.params and param.name not in ignored:
                value = us.param_value(param, entry.params[param.name])[0]
            box.setValue(value)
            box.valueChanged.connect(lambda _=None: self._param_buttons())
            box.lineEdit().textEdited.connect(lambda _=None: self._param_buttons())    # typed, not read yet
            self.params_grid.addWidget(box, i, 1)
            bounds = '' if (low, high) == us.TYPE_BOUNDS[kind] else \
                f' · {us.value_text(kind, low)} to {us.value_text(kind, high)}'
            note = QLabel(f'default {us.value_text(kind, default)}{bounds}')
            note.setObjectName('muted')
            self.params_grid.addWidget(note, i, 2)
            self._fields.append((param, kind, box, box.value()))
        lines = [f'Not run: {name}: {why}' for name, why in ignored.items()]
        self.params_note.setText('\n'.join([PARAMS_NOTE, *lines]))
        self._param_buttons()

    @staticmethod
    def _box(kind, spec, default, low, high):
        places, lo, hi = spec
        box = QDoubleSpinBox() if kind == 'float' else QSpinBox()
        box.setFont(time_font())
        if kind == 'float':
            box.setDecimals(places)
            box.setSingleStep(box_step(default, low, high, places))
        box.setRange(lo, hi)
        box.setLocale(QLocale.c())      # the file's notation: a decimal point, no group separators
        box.setKeyboardTracking(False)
        return box

    def _values(self):
        """{name: value} the shader runs with: a box left as shown keeps what is set (or the file's default,
        never rewritten); a changed box its value, left out where it is the default."""
        row = self.selected()
        entry = self.model.entries[row] if row is not None and row < len(self.model.entries) else None
        set_now = entry.params if entry is not None else {}
        out = {}
        for param, kind, box, shown in self._fields:
            if box.value() == shown:
                if param.name in set_now and param.name not in self._ignored:
                    out[param.name] = set_now[param.name]
                continue
            value = us.value_text(kind, box.value())
            if us.param_value(param, value)[0] != us.param_range(param)[0][0]:
                out[param.name] = value
        return out

    def _typing(self):
        """A box holds typed text not yet read as its value (it is on Enter or leaving the box)."""
        return any(box.cleanText() != box.textFromValue(box.value()) for _, _, box, _ in self._fields)

    def _param_buttons(self):
        row = self.selected()
        entry = self.model.entries[row] if row is not None and row < len(self.model.entries) else None
        self.apply_values_button.setEnabled(entry is not None and bool(self._fields)
                                            and (self._typing() or self._values() != entry.params))
        self.defaults_button.setEnabled(entry is not None and bool(entry.params))

    def apply_values(self):
        """The values in the boxes run (those equal to their default are not kept): checked on this GPU first."""
        row = self.selected()
        if row is not None:
            for _, _, box, _ in self._fields:
                box.interpretText()         # a value typed and not yet read
            self.model.set_params(row, self._values())

    def default_values(self):
        """Back to the file's own values."""
        row = self.selected()
        if row is not None:
            self.model.set_params(row, {})

    def _buttons(self):
        row = self.selected()
        count = len(self.model.entries)
        self.remove_button.setEnabled(row is not None)
        self.check_button.setEnabled(row is not None)
        self.up_button.setEnabled(row is not None and row > 0)
        self.down_button.setEnabled(row is not None and row < count - 1)

    def add_files(self):
        paths, _ = QFileDialog.getOpenFileNames(self, 'Add your shaders', '',
                                                'mpv shaders (*.glsl *.hook);;All files (*)')
        if not paths:
            return
        refused = self.model.add(paths)
        self.refused.setText('\n'.join(f'Not added: {name}: {why}' for name, why in refused))
        if len(refused) < len(paths):
            self.table.selectRow(len(self.model.entries) - 1)

    def remove_selected(self):
        row = self.selected()
        if row is not None:
            self.model.remove(row)

    def move_selected(self, delta):
        row = self.selected()
        if row is not None:
            self.model.move(row, delta)
            self.table.selectRow(max(0, min(len(self.model.entries) - 1, row + delta)))

    def check_again(self):
        row = self.selected()
        if row is not None:
            self.model.check_again(row)

    def showEvent(self, event):
        self._shown = None
        self._params_shown = False
        self.model.refresh()        # files edited meanwhile are read again (off the UI thread)
        self.refresh()
        super().showEvent(event)


__all__ = ['ShaderEditor', 'check_text', 'status_text']
