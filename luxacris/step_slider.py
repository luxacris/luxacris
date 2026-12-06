# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""A short list of steps as one inline control in the gear menus (design 11.17: Motion's Pictures
per second): the title and the value in effect, then a slider over the steps with each step's
label under it. A picture menu row of kind 'slider' (player_ui.picture_rows) gives the steps, lowest
first: {'label', 'title', 'checked', 'enabled', 'tip', 'change'}.

The slider snaps to the steps. A step that cannot be picked (greyed in a list) is skipped: the keys
step over it, the mouse takes the nearest step that can. A pick is sent when the mouse is released
and at each key (the page is rebuilt after it); while the handle is dragged the value shows the
step under it. The step in effect sends nothing, unless the row says 'repick' (a pick of it does more:
White level and Expansion peak also pick the SDR mode that uses them)."""
from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSlider, QToolTip, QVBoxLayout, QWidget

from . import design_tokens as T


class StepTrack(QSlider):
    """The slider: one position a step. ``picked`` carries the step's index."""
    picked = Signal(int)

    def __init__(self, title, steps, k=1.0, parent=None, repick=False):
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.k = k
        self.steps = steps
        self.repick = repick      # the step in effect is sent too
        self.setRange(0, max(0, len(steps) - 1))
        self.setPageStep(1)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)    # a click does not leave a focus mark
        self.setAccessibleName(title)
        self.setProperty('title', title)          # the page is refocused by its title after a pick
        self.setProperty('menuStop', True)        # Up and Down stop on it (focus_row)
        self.chosen = next((i for i, step in enumerate(steps) if step.get('checked')), None)
        self.show_index(self.chosen)

    def show_index(self, index):
        """The handle on step ``index`` (None: no step in effect, the handle at the lowest)."""
        self.blockSignals(True)
        self.setValue(0 if index is None else index)
        self.blockSignals(False)
        step = self.steps[index] if index is not None else None
        greyed = [f"{s['title']}: {s['tip']}" if s.get('tip') else s['title']
                  for i, s in enumerate(self.steps) if not self.usable(i)]
        said = step['title'] if step else ''
        if step and step.get('tip'):          # what the labels' tooltips say (Default, Custom, what Auto uses)
            said = f"{said} · {step['tip']}"
        if greyed:
            said = f"{said}. Not available: {'; '.join(greyed)}".lstrip('. ')
        self.setAccessibleDescription(said)

    def usable(self, index):
        return 0 <= index < len(self.steps) and self.steps[index].get('enabled', True)

    def inset(self):
        """Half the handle's width (QSlider::handle, 12 px at every scale): where the first and last steps sit."""
        return 6

    def place_at(self, x):
        """The step position nearest widget x, usable or not."""
        travel = max(1, self.width() - 2 * self.inset())
        return min(len(self.steps) - 1, max(0, round((x - self.inset()) / travel * max(1, len(self.steps) - 1))))

    def index_at(self, x):
        """The usable step nearest widget x, or None where none is."""
        travel = max(1, self.width() - 2 * self.inset())
        place = (x - self.inset()) / travel * max(1, len(self.steps) - 1)
        usable = [i for i in range(len(self.steps)) if self.usable(i)]
        return min(usable, key=lambda i: abs(i - place)) if usable else None

    def next_usable(self, index, direction):
        index += direction
        while 0 <= index < len(self.steps):
            if self.usable(index):
                return index
            index += direction
        return None

    def _pick(self, index):
        if index is not None and (index != self.chosen or self.repick):
            self.picked.emit(index)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.setSliderDown(True)
            self._drag(event.position().x())
            event.accept()
        else:
            event.ignore()      # only the left button moves the handle (Fusion jumps it on the middle one)

    def _drag(self, x):
        index = self.index_at(x)
        if self.chosen is not None and self.chosen in (self.place_at(x), index):
            self.show_index(self.chosen)       # over the step in effect, or nearest to it: its value shows
            self.parent_control().restore()
            return
        if index is not None:
            self.blockSignals(True)
            self.setValue(index)
            self.blockSignals(False)
            self.parent_control().preview(index)

    def mouseMoveEvent(self, event):
        if self.isSliderDown():
            self._drag(event.position().x())
            event.accept()
        else:
            event.ignore()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.isSliderDown():
            self.setSliderDown(False)
            event.accept()
            x = event.position().x()
            index = self.index_at(x)
            if self.repick and self.chosen is not None and self.place_at(x) == self.chosen:
                index = self.chosen
            if index is None or (not self.repick and (index == self.chosen or self.place_at(x) == self.chosen)):
                self.show_index(self.chosen)           # back to the step in effect
                self.parent_control().restore()
            else:
                self.picked.emit(index)
        else:
            event.ignore()

    def keyPressEvent(self, event):
        key = event.key()
        start = self.chosen if self.chosen is not None else -1
        if key in (Qt.Key.Key_Left, Qt.Key.Key_PageDown):
            index = self.next_usable(start, -1) if self.chosen is not None else None
        elif key in (Qt.Key.Key_Right, Qt.Key.Key_PageUp):
            index = self.next_usable(start, 1)
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space) and self.repick:
            index = self.chosen                # the step in effect, again
        elif key == Qt.Key.Key_Home:
            index = self.next_usable(-1, 1)
        elif key == Qt.Key.Key_End:
            index = self.next_usable(len(self.steps), -1)
        else:
            super().keyPressEvent(event)
            return
        self._pick(index)
        event.accept()

    def wheelEvent(self, event):
        event.ignore()      # the wheel scrolls the page

    def parent_control(self):
        widget = self.parentWidget()
        while widget is not None and not isinstance(widget, StepSlider):
            widget = widget.parentWidget()
        return widget


class StepScale(QWidget):
    """The steps' labels under the slider, each centred on its step; a step that cannot be picked
    is drawn in the disabled colour."""

    def __init__(self, track, k=1.0, parent=None):
        super().__init__(parent)
        self.track = track
        self.k = k
        self.setFixedHeight(max(1, round(16 * k)))
        self.setMouseTracking(True)

    def event(self, event):
        if event.type() == QEvent.Type.ToolTip:
            index = self.track.place_at(event.pos().x())
            step = self.track.steps[index] if self.track.steps else None
            if step and step.get('tip'):
                QToolTip.showText(event.globalPos(), step['tip'], self)
            else:
                QToolTip.hideText()
                event.ignore()
            return True
        return super().event(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        font = painter.font()
        font.setPixelSize(max(1, round(T.TYPE_CAPTION[0] * self.k)))
        painter.setFont(font)
        metrics = painter.fontMetrics()
        for index, x, label in self.placed(metrics):
            painter.setPen(QColor(T.TEXT_SECONDARY if self.track.usable(index) else T.TEXT_DISABLED))
            painter.drawText(x, metrics.ascent(), label)

    def placed(self, metrics):
        """(index, x, label) of the labels drawn: each centred on its step, the end labels kept inside; the ends
        first, then the others left to right, a label that would touch one already placed left out."""
        steps = self.track.steps
        inset = self.track.inset()
        travel = max(1, self.width() - 2 * inset)
        last = max(1, len(steps) - 1)
        gap = max(1, round(4 * self.k))
        spans = {}
        order = [0, len(steps) - 1] + list(range(1, len(steps) - 1)) if len(steps) > 1 else list(range(len(steps)))
        for index in order:
            label = steps[index]['label']
            if not label:
                continue            # a step without a label takes no place (the levels label a few of theirs)
            width = metrics.horizontalAdvance(label)
            x = round(inset + index / last * travel - width / 2)
            x = min(max(0, x), self.width() - width)     # the end labels stay inside
            if all(x + width + gap <= left or right + gap <= x for left, right, _ in spans.values()):
                spans[index] = (x, x + width, label)
        return [(index, spans[index][0], spans[index][2]) for index in sorted(spans)]


class StepSlider(QWidget):
    """The inline control: title and value, then the slider and its labels. ``picked`` carries the
    step picked (its dict); ``previewed`` the step under the handle while it is dragged, None once it is back on
    the step in effect or let go without a pick. With fewer than two steps there is no slider: the title and
    value alone. ``glyph``: a QIcon for the rows' glyph column (None: the column stays empty)."""
    picked = Signal(dict)
    previewed = Signal(object)

    def __init__(self, title, value, steps, k=1.0, tip='', parent=None, glyph=None, repick=False):
        super().__init__(parent)
        self.title, self.value, self.steps = title, value, list(steps)
        px = lambda size: max(1, round(size * k))    # noqa: E731
        self.setStyleSheet('background: transparent;')
        self.setAccessibleName(title)
        if tip:
            self.setToolTip(tip)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(px(14), px(8), px(20), px(6))     # the rows' columns (player_ui.row)
        outer.setSpacing(0)
        heading = QHBoxLayout()
        heading.setSpacing(px(16))
        mark = QLabel()                           # the rows' glyph column
        mark.setFixedSize(px(24), px(24))
        if glyph is not None:
            mark.setPixmap(glyph.pixmap(px(24), px(24)))
        heading.addWidget(mark)
        heading.addWidget(QLabel(title), 1)
        self.shown = QLabel(value)
        self.shown.setStyleSheet(f'color: {T.TEXT_SECONDARY};')
        heading.addWidget(self.shown)
        outer.addLayout(heading)
        self.track = None
        if len(self.steps) >= 2:
            self.track = StepTrack(title, self.steps, k, repick=repick)
            self.track.setFixedHeight(px(28))
            self.track.setStyleSheet(f'QSlider:focus {{ background: {T.rgba(T.TINT, T.TINT_HOVER)}; }}')
            self.track.picked.connect(lambda index: self.picked.emit(self.steps[index]))
            line = QVBoxLayout()
            line.setContentsMargins(px(40), px(4), 0, 0)
            line.setSpacing(0)
            line.addWidget(self.track)
            line.addWidget(StepScale(self.track, k))
            outer.addLayout(line)

    def preview(self, index):
        """While the handle is dragged: the value of the step under it."""
        self.shown.setText(self.steps[index]['title'])
        self.previewed.emit(self.steps[index])

    def restore(self):
        self.shown.setText(self.value)
        self.previewed.emit(None)

    def end_drag(self):
        """The handle's drag ends without a pick (the player ended it: a new file): the step in effect shows again
        and the release picks nothing. Whether a drag was held."""
        track = self.track
        if track is None or not track.isSliderDown():
            return False
        track.setSliderDown(False)
        track.show_index(track.chosen)
        self.shown.setText(self.value)
        return True

    def cancel(self):
        """Its menu ends the drag (it closed, or drew its page again: Escape on a page goes back): as end_drag, and
        a step shown on the picture goes."""
        if self.end_drag():
            self.previewed.emit(None)

    def pick_title(self, title):
        """Pick the step titled ``title`` as the slider would (the control channel); False where no step that
        can be picked has it."""
        index = next((i for i, step in enumerate(self.steps) if step['title'] == title), None)
        if index is None or not self.steps[index].get('enabled', True):
            return False
        if self.track is not None and index == self.track.chosen and not self.track.repick:
            return True                # the step in effect: nothing to send
        self.picked.emit(self.steps[index])
        return True
