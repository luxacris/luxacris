# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The player's chrome over the native mpv surface.

The translucent controls are an owned tool window: ordinary Qt children cannot
alpha-composite over mpv's GPU swap chain (Vulkan or Direct3D 11) on Windows.
"""
import re
import time
from functools import lru_cache

from PySide6.QtCore import Qt, QMargins, QPoint, QRect, QRectF, QSize, QTimer, QEvent, Signal
from PySide6.QtGui import QColor, QCursor, QFont, QFontMetrics, QIcon, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import (QApplication, QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QLabel, QLineEdit, QDialog, QFrame, QScrollArea, QMenu, QSlider, QStyle, QStyleOptionSlider,
    QToolTip)

from . import design_tokens as T
from . import icons
from . import display_menu
from . import local_speed
from . import preset_menu
from . import rescale_pipeline
from . import subtitle_size
from . import subtitle_text
from . import youtube_audio
from .config import (DEBAND_STRENGTHS, DENOISERS, DITHERS, GPU_FIT, LEVELS, MOTION_AUTO, MOTION_LEVELS, MOTION_MODES,
                     SHARPENERS, clock_text, level_text)
from .audio_menu import delay_text
from .local_media import SUBTITLE_MODES
from .picture_status import switch_value
from .step_slider import StepSlider
from .view_math import PAGE_SHOTS, SHOT_PAGES, SIZE_PAGES
from .display_menu import DISPLAY_PAGES, DISPLAY_PARENTS, DISPLAY_TITLES, display_rows
from .page_playlist import page_playlist_of
from .subtitles import language, language_name

# The approved palette and type (luxacris/design_tokens.py, docs/brand/design-code.md): ink
# surfaces, beam-yellow accent, the orange-to-yellow beam on the seek bar only.
STYLE = f"""
QWidget {{ background: {T.SURFACE_BASE}; color: {T.TEXT_PRIMARY}; font-family: "{T.FONT_FAMILY}", "{T.FONT_FALLBACK}";
 font-size: {T.TYPE_BODY[0]}px; }}
QLabel {{ background: transparent; }}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit {{
 background: {T.SURFACE_OVERLAY}; border: 1px solid {T.BORDER_CONTROL}; border-radius: 4px; padding: 7px;
 selection-background-color: {T.SELECTION}; }}
QPushButton {{ background: transparent; border: none; padding: 8px 12px; border-radius: 4px; }}
QPushButton:hover, QPushButton:focus {{ background: {T.rgba(T.TINT, T.TINT_HOVER)}; }}
QPushButton:disabled {{ color: {T.TEXT_DISABLED}; }}
QPushButton#primary {{ background: {T.ACCENT}; color: {T.TEXT_ON_ACCENT}; font-weight: {T.TYPE_BODY_STRONG[1]}; }}
QPushButton#primary:hover, QPushButton#primary:focus {{ background: {T.ACCENT_HOVER}; }}
QPushButton#primary:pressed {{ background: {T.ACCENT_PRESSED}; }}
QPushButton#primary:disabled {{ background: {T.ACCENT_MUTED}; color: {T.TEXT_ON_ACCENT}; }}
QSlider::groove:horizontal {{ height: 3px; background: {T.VOLUME_TRACK}; }}
QSlider#seek::groove:horizontal {{ background: {T.SEEK_TRACK}; }}
QSlider::sub-page:horizontal {{ background: {T.TEXT_PRIMARY}; }}
QSlider#seek::sub-page:horizontal {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
 stop:0 {T.SEEK_PLAYED_START}, stop:1 {T.SEEK_PLAYED_END}); }}
QSlider::handle:horizontal {{ background: {T.SEEK_HANDLE}; width: 12px; margin: -5px 0; border-radius: 6px; }}
QSlider#volume::sub-page:horizontal, QSlider#volume::handle:horizontal {{ background: {T.TEXT_PRIMARY}; }}
QSlider#volume::groove:horizontal:disabled {{ background: {T.rgba(T.TINT, T.TINT_TRACK_DISABLED)}; }}
QSlider#volume::sub-page:horizontal:disabled, QSlider#volume::handle:horizontal:disabled {{ background: {T.TEXT_DISABLED}; }}
QLabel#error {{ background: {T.ERROR_SURFACE}; color: {T.TEXT_PRIMARY}; }}
QFrame#errorBanner {{ background: {T.ERROR_SURFACE}; }}
QWidget#playbackLog QPushButton {{ border: 2px solid transparent; }}
QWidget#playbackLog QPushButton:focus {{ border: 2px solid {T.FOCUS_RING}; }}
QFrame#noticeBanner {{ background: {T.INFO_SURFACE}; }}
QFrame#warningBanner {{ background: {T.WARNING_SURFACE}; }}
QFrame#noteBanner {{ background: {T.INFO_SURFACE}; }}
QScrollArea {{ border: none; background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 6px; }}
QScrollBar::handle:vertical {{ background: {T.BORDER_CONTROL}; border-radius: 3px; min-height: 24px; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QToolTip, QMenu {{ background: {T.SURFACE_OVERLAY}; color: {T.TEXT_PRIMARY}; border: none; padding: 6px; }}
QMenu::item {{ padding: 9px 24px; }}
QMenu::item:selected {{ background: {T.SURFACE_HOVER}; }}
"""


# A control-bar toggle that is on (subtitles, playback info): underlined.
ON_STYLE = f'border-bottom: 3px solid {T.ACCENT};'


# A message's kind is never colour alone (design-code.md): its hue, an icon and a word.
# A warning is a real caution (something will not work as chosen, or may surprise); a note
# is purely informational (why a setting does nothing right now). docs/dev/names.md ("Note or Warning") lists each.
MESSAGE_KINDS = {'error': (T.ERROR, T.ERROR_ICON, 'Error'),
                 'warning': (T.WARNING, T.WARNING_ICON, 'Warning'),
                 'info': (T.INFO, T.INFO_ICON, 'Note')}


class MessageLabel(QLabel):
    """Wrapped text that starts with its kind's word ("Error: ", "Warning: ", "Note: ") and
    shows the kind's icon in its left margin, beside the first line."""
    def __init__(self, kind, text='', icon_x=12, icon_size=20, margins=(44, 12, 12, 12), parent=None):
        super().__init__(parent)
        self.kind = kind
        hue, glyph, self.word = MESSAGE_KINDS[kind]
        self.hue = hue
        self.glyph = icons.icon(glyph, color=hue)
        self.icon_x, self.icon_size = icon_x, icon_size
        self.setWordWrap(True)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)   # the icon sits by line 1
        # Margins (not style-sheet padding) so heightForWidth sizes the wrapped text exactly.
        self.setContentsMargins(*margins)
        self.setText(text)

    def setText(self, text):
        prefix = f'{self.word}: '
        super().setText(text if not text or text.startswith(prefix) else prefix + text)

    def message(self):
        """The text without its kind's word."""
        return self.text().removeprefix(f'{self.word}: ')

    def paintEvent(self, event):
        super().paintEvent(event)
        line = QFontMetrics(self.font()).height()
        top = self.contentsRect().top() + (line - self.icon_size) // 2
        QPainter(self).drawPixmap(self.icon_x, top, self.glyph.pixmap(self.icon_size, self.icon_size))


class RingButton(QPushButton):
    """A button with the focus ring of design-code 2: 2 px of FOCUS_RING drawn 2 px outside the
    button, in its style sheet's margin (MARGIN, kept with or without focus, so nothing moves when
    focus comes), so it never sits on the yellow. Shown for keyboard focus, not after a click.
    ``style``, ``hover``, ``pressed``: the button's own declarations in each state; ``radius``: its
    corners (the ring's are GAP rounder)."""
    RING, GAP = 2, 2
    MARGIN = RING + GAP

    def __init__(self, text='', style='', radius=4, hover='', pressed='', parent=None):
        super().__init__(text, parent)
        self.radius = radius
        self._keyboard = False
        sheet = f'QPushButton {{ {style} border-radius: {radius}px; margin: {self.MARGIN}px; }}'
        if hover:
            sheet += f' QPushButton:hover {{ {hover} }}'
        if pressed:
            sheet += f' QPushButton:pressed {{ {pressed} }}'
        self.setStyleSheet(sheet)

    def focusInEvent(self, event):
        self._keyboard = event.reason() != Qt.FocusReason.MouseFocusReason
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event):
        self._keyboard = False
        super().focusOutEvent(event)
        self.update()

    def ring_shown(self):
        """Focus came from the keyboard (or the page itself), not from a click; tracked by the focus
        events, which are what Windows' focus sends."""
        return self._keyboard

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.ring_shown():
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QPen(QColor(T.FOCUS_RING), self.RING))
            half = self.RING / 2
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(half, half, -half, -half),
                                    self.radius + self.GAP, self.radius + self.GAP)


class _Banner(QFrame):
    """The banners' buttons (ErrorBanner, NoticeBanner, MessageBanner): flat, the focus ring outside
    them (RingButton), their margin part of the banner's own."""

    def _button(self, text, tip, slot, back=True):
        button = RingButton(text)
        button.setToolTip(tip)
        button.setAccessibleDescription(tip)
        # Tab reaches it; a click does not take the keyboard from the list or the video.
        button.setFocusPolicy(Qt.FocusPolicy.TabFocus)

        def pressed(_=False):
            keyboard = back and button.hasFocus()      # pressed from the keyboard: the focus was here
            slot()
            if keyboard and self.refocus is not None:
                self.refocus()
        button.clicked.connect(pressed)
        return button


class ErrorBanner(_Banner):
    """The error banner above the home page or the video (both players): the message
    (MessageLabel 'error') and what can be done about it: Show log (the Playback log), Remove
    (the failing entry, only where the player offers it: offer_remove) and Close. A new message
    (show_error) withdraws the last one's Remove. After Close or Remove pressed from the keyboard,
    `refocus()` gives the keyboard back to the list or the video (a click never took it)."""

    def __init__(self, show_log, refocus=None, parent=None):
        super().__init__(parent)
        self.refocus = refocus
        self.setObjectName('errorBanner')
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 4 - RingButton.MARGIN, 8 - RingButton.MARGIN, 4 - RingButton.MARGIN)
        layout.setSpacing(0)      # the buttons' margins (RingButton.MARGIN) keep them apart
        self.label = MessageLabel('error', margins=(44, 8, 12, 8))
        self.label.setObjectName('error')
        self.label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.label, 1)
        self.log_button = self._button('Show log', 'Open the Playback log', show_log, back=False)
        self.remove_button = self._button('Remove', '', self.remove)
        self.remove_button.hide()
        self.close_button = self._button('Close', 'Close this message', self.hide)
        for button in (self.log_button, self.remove_button, self.close_button):
            layout.addWidget(button, 0, Qt.AlignmentFlag.AlignTop)
        self._remove = None
        self.shown = 0      # messages shown so far: a caller tells a new one from the last (local_tour)

    # The message text, as MessageLabel keeps it ("Error: " + the message).
    def setText(self, text):
        self.label.setText(text)

    def text(self):
        return self.label.text()

    def message(self):
        return self.label.message()

    def show_error(self, text):
        """Show `text`; Remove waits for the player to offer it for this message."""
        self.offer_remove(None)
        self.label.setText(text)
        self.shown += 1
        self.show()

    def offer_remove(self, action, tip=''):
        """`action()` takes the failing entry out of where it is listed (None: no Remove)."""
        self._remove = action
        self.remove_button.setToolTip(tip)
        self.remove_button.setAccessibleDescription(tip)
        self.remove_button.setVisible(action is not None)

    def remove(self):
        action, self._remove = self._remove, None
        self.hide()
        self.remove_button.hide()
        if action is not None:
            action()


class NoticeBanner(_Banner):
    """A quiet notice above the home page or the video (both players), in the error banner's
    place and form on the info surface: "Note: " + the text, one action and Close. It never takes
    the keyboard or activates the window (the buttons are TabFocus, as the error banner's). Today
    it says a newer release is out (luxacris.release_check): Download opens its page in the
    browser, Close keeps that version quiet."""

    def __init__(self, refocus=None, parent=None):
        super().__init__(parent)
        self.refocus = refocus
        self.setObjectName('noticeBanner')
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 4 - RingButton.MARGIN, 8 - RingButton.MARGIN, 4 - RingButton.MARGIN)
        layout.setSpacing(0)      # the buttons' margins (RingButton.MARGIN) keep them apart
        self.label = MessageLabel('info', margins=(44, 8, 12, 8))
        self.label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.label, 1)
        self.action_button = self._button('', '', self.act, back=False)
        self.close_button = self._button('Close', 'Close this message', self.dismiss)
        for button in (self.action_button, self.close_button):
            layout.addWidget(button, 0, Qt.AlignmentFlag.AlignTop)
        self._action = self._closed = None

    def show_notice(self, text, action_text, action_tip, action, closed=None):
        """Show `text` with the button `action_text` (`action()` when pressed; the notice stays) and
        Close (`closed()`, then hidden where it answers that the Close was kept)."""
        self.label.setText(text)
        self.action_button.setText(action_text)
        self.action_button.setToolTip(action_tip)
        self.action_button.setAccessibleDescription(action_tip)
        self._action, self._closed = action, closed
        self.show()

    def text(self):
        return self.label.text()

    def message(self):
        return self.label.message()

    def act(self):
        if self._action is not None:
            self._action()

    def dismiss(self):
        if self._closed is None or self._closed():
            self._closed = None
            self.hide()


class MessageBanner(_Banner):
    """Why this window cannot be reached, above the home page or the video (both players), in the
    error banner's place and form: "Warning: " on the warning surface, or "Note: " on the info
    surface for a normal state, then the text and Close. It never takes the keyboard or activates
    the window. Today: who holds the browser connection (app.py) and why a hand-off did not reach
    the open window or cannot be served (local_app.py)."""

    SURFACES = {'warning': 'warningBanner', 'info': 'noteBanner'}

    def __init__(self, refocus=None, parent=None):
        super().__init__(parent)
        self.refocus = refocus
        self.setObjectName('warningBanner')
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 4 - RingButton.MARGIN, 8 - RingButton.MARGIN, 4 - RingButton.MARGIN)
        layout.setSpacing(0)      # the buttons' margins (RingButton.MARGIN) keep them apart
        self.labels = {kind: MessageLabel(kind, margins=(44, 8, 12, 8)) for kind in self.SURFACES}
        for label in self.labels.values():
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            layout.addWidget(label, 1)
        self.label = self.labels['warning']
        self.labels['info'].hide()
        self.close_button = self._button('Close', 'Close this message', self.hide)
        layout.addWidget(self.close_button, 0, Qt.AlignmentFlag.AlignTop)

    def show_message(self, text, kind='warning'):
        """Show `text` as a Warning ('warning') or a Note ('info')."""
        self.label = self.labels[kind]
        for other, label in self.labels.items():
            label.setVisible(other == kind)
        self.label.setText(text)
        self.setObjectName(self.SURFACES[kind])
        self.style().unpolish(self)
        self.style().polish(self)
        self.show()

    def kind(self):
        return self.label.kind

    def text(self):
        return self.label.text()

    def message(self):
        return self.label.message()


@lru_cache(maxsize=32)
def icon(name):
    return icons.icon('mdi6.' + name, color=T.TEXT_PRIMARY, color_active=T.TEXT_PRIMARY)


class IconButton(QPushButton):
    """Icon-only: its name is its tooltip and accessible name (icon_button), never text on it."""


class PlayButton(IconButton):
    """The console's play/pause: the largest target, round, in the middle of the bar
    (design-code 9). A 2 px ring in TEXT_PRIMARY around the 24 px glyph;
    hovered or pressed, the ring's inside lightens. Never yellow: yellow marks state."""
    ring = 2.0     # px; Controls.apply_scale scales it with the console

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        ring = QRectF(self.rect()).adjusted(self.ring, self.ring, -self.ring, -self.ring)
        pen = painter.pen()
        pen.setColor(QColor(T.TEXT_PRIMARY if self.isEnabled() else T.TEXT_DISABLED))
        pen.setWidthF(self.ring)
        painter.setPen(pen)
        rest, hovered, pressed = T.TINT_PLAY
        painter.setBrush(QColor(*T.rgb(T.TINT), pressed if self.isDown() else hovered if self.underMouse() else rest))
        painter.drawEllipse(ring)
        size = self.iconSize()
        mode = QIcon.Mode.Normal if self.isEnabled() else QIcon.Mode.Disabled
        self.icon().paint(painter, QRect(QPoint((self.width() - size.width()) // 2,
                                                (self.height() - size.height()) // 2), size), mode=mode)


BAR_GLYPH = T.ICON_SIZES[2]    # 24 px glyphs in the player bar (design-code 5, 9)


def icon_button(name, text, callback, parent=None, cls=IconButton, size=48):
    button = cls(parent)
    button.setIcon(icon(name))
    button.setIconSize(QSize(BAR_GLYPH, BAR_GLYPH))
    button.setFixedSize(size, size)
    button.setToolTip(text)
    button.setAccessibleName(text)
    button.clicked.connect(callback)
    return button


class SeekBar(QSlider):
    """Click-to-seek, retaining QSlider's keyboard and accessibility behavior. The wheel goes to the
    player (``wheeled``: angleDelta's y and x; PlayerWindow.wheel_turned with seek=True)."""
    seekRequested = Signal()
    wheeled = Signal(int, int)
    # Pointer over the bar (not dragging): the fraction 0-1 under it and the
    # pointer's global position for the preview popup.
    hoverMoved = Signal(float, QPoint)
    hoverLeft = Signal()

    def __init__(self, *args):
        super().__init__(*args)
        self.marks = []  # chapter starts as fractions 0-1, drawn as ticks
        self.ranges = []  # [(start, end, QColor)] fractions 0-1, drawn as a 4 px band (A-B loop)
        self._hovering = False
        self.k = 1.0      # the console's scale (Controls.apply_scale)
        self.setMouseTracking(True)

    def set_scale(self, k):
        self.k = k
        self.update()

    def inset(self):
        """Half the handle's width: where 0 and 1 sit."""
        return max(1, round(6 * self.k))

    def _x(self, fraction):
        # Same geometry as _fraction(): the handle's inset on both ends.
        inset = self.inset()
        return round(inset + max(0.0, min(1.0, fraction)) * max(1, self.width() - 2 * inset))

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.marks and not self.ranges:
            return
        painter = QPainter(self)
        painter.setPen(Qt.PenStyle.NoPen)
        band, tick = max(1, round(4 * self.k)), max(1, round(6 * self.k))
        for start, end, color in self.ranges:
            left, right = sorted((self._x(start), self._x(end)))
            painter.fillRect(left, self.height() // 2 - band // 2, max(1, right - left), band, QColor(color))
        painter.setBrush(QColor(*T.rgb(T.SHADE), T.SHADE_SEEK_MARK))
        top = self.height() // 2 - tick // 2
        width = max(2, round(2 * self.k))
        for mark in self.marks:
            painter.drawRect(self._x(mark) - width // 2, top, width, tick)

    def keyPressEvent(self, event):
        previous = self.value()
        super().keyPressEvent(event)
        if self.value() != previous:
            self.seekRequested.emit()

    def wheelEvent(self, event):
        # QSlider's own wheel moved 3 of 10000 steps a notch: no seek anyone could see.
        self.wheeled.emit(event.angleDelta().y(), event.angleDelta().x())
        event.accept()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._end_hover()  # dragging: the hover popup gives way to the handle
            self.setSliderDown(True)
            self._position(event)
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.isSliderDown():
            self._position(event)
        else:
            if self.isEnabled():
                self._hovering = True
                self.hoverMoved.emit(self._fraction(event),
                                     self.mapToGlobal(event.position().toPoint()))
            super().mouseMoveEvent(event)

    def hideEvent(self, event):
        self._end_hover()
        super().hideEvent(event)

    def leaveEvent(self, event):
        self._end_hover()
        super().leaveEvent(event)

    def changeEvent(self, event):
        if event.type() == QEvent.Type.EnabledChange and not self.isEnabled():
            self._end_hover()  # e.g. the file closed under the pointer
        super().changeEvent(event)

    def _end_hover(self):
        if self._hovering:
            self._hovering = False
            self.hoverLeft.emit()

    def _fraction(self, event):
        inset = self.inset()
        return max(0.0, min(1.0, (event.position().x() - inset) / max(1, self.width() - 2 * inset)))

    def _position(self, event):
        fraction = self._fraction(event)
        self.setValue(round(self.minimum() + fraction * (self.maximum() - self.minimum())))

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.isSliderDown():
            self._position(event)
            self.setSliderDown(False)  # emits sliderReleased exactly once
        else:
            super().mouseReleaseEvent(event)


class VolumeSlider(QSlider):
    """The console's volume, as the seek bar: a click puts the handle under the pointer and a drag
    from anywhere on the slider follows it (QSlider's own click stepped 10 toward the pointer and
    its drag moved only from the handle). The wheel goes to the player (``wheeled``: angleDelta's y
    and x; PlayerWindow.wheel_turned, the step of the wheel over the picture), not QSlider's 3 a
    notch. The keys keep QSlider's steps."""
    wheeled = Signal(int, int)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.setSliderDown(True)
            self._position(event)
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.isSliderDown():
            self._position(event)
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.isSliderDown():
            self._position(event)
            self.setSliderDown(False)
        else:
            super().mouseReleaseEvent(event)

    def wheelEvent(self, event):
        self.wheeled.emit(event.angleDelta().y(), event.angleDelta().x())
        event.accept()

    def _position(self, event):
        """The value under the pointer: the handle's centre on it, as the style draws the handle."""
        option = QStyleOptionSlider()
        self.initStyleOption(option)
        style = self.style()
        groove = style.subControlRect(QStyle.ComplexControl.CC_Slider, option, QStyle.SubControl.SC_SliderGroove, self)
        handle = style.subControlRect(QStyle.ComplexControl.CC_Slider, option, QStyle.SubControl.SC_SliderHandle, self)
        span = max(1, groove.width() - handle.width())
        x = round(event.position().x() - groove.x() - handle.width() / 2)
        self.setValue(QStyle.sliderValueFromPosition(self.minimum(), self.maximum(), x, span))


class Switch(QWidget):
    """A menu switch: a yellow pill with an ink knob when on. Display only; the row toggles."""
    def __init__(self, checked, parent=None, scale=1.0):
        super().__init__(parent)
        self.checked = checked
        self.setFixedSize(round(36 * scale), round(20 * scale))
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        enabled = self.isEnabled()
        # A disabled switch that is on (forced by another setting) stays a dim yellow; the
        # knob's side tells on from off without colour.
        painter.setBrush(QColor(T.ACCENT if self.checked and enabled else
                                T.ACCENT_MUTED if self.checked else
                                T.SWITCH_TRACK_OFF if enabled else T.TEXT_DISABLED))
        radius = self.height() / 2
        painter.drawRoundedRect(QRectF(self.rect()), radius, radius)
        painter.setBrush(QColor(T.TEXT_ON_ACCENT if self.checked and enabled else T.SWITCH_KNOB_OFF))
        gap = self.height() / 10            # 2 px at 36x20
        knob = self.height() - 2 * gap
        painter.drawEllipse(QRectF(self.width() - gap - knob if self.checked else gap, gap, knob, knob))


class ElideLabel(QLabel):
    """A one-line label that ends in … instead of clipping when too narrow.
    `keep` is the width it keeps before giving way to its neighbours."""
    def __init__(self, text='', keep=0, parent=None):
        super().__init__(parent)
        self.keep = keep
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.full_text = ''
        self.set_full_text(text)

    def set_full_text(self, text):
        self.full_text = text
        self._elide()
        self.updateGeometry()

    def elided(self):
        return self.text() != self.full_text

    def sizeHint(self):
        self.ensurePolished()
        margins = self.contentsMargins()
        return QSize(self.fontMetrics().horizontalAdvance(self.full_text) + margins.left() + margins.right() + 1,
                     super().sizeHint().height())

    def minimumSizeHint(self):
        return QSize(min(self.keep, self.sizeHint().width()), super().minimumSizeHint().height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._elide()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._elide()
            self.updateGeometry()     # the layout asks the size again, in the font the style gave it

    def _elide(self):
        shown = self.fontMetrics().elidedText(self.full_text, Qt.TextElideMode.ElideRight,
                                              max(0, self.contentsRect().width()))
        if shown != self.text():
            super().setText(shown)


def compact_summary(text, fits):
    """A summary of stages ('Deband · Double → Downscale') that ``fits(text)`` its column:
    the whole, else the leading stages and how many more ('Deband · Double · +1 more'; a
    chain's steps count one by one; 'more', so no count reads as a plugin's level). The row's
    tooltip and accessible name carry the whole (SettingsMenu.main_row)."""
    if fits(text):
        return text
    parts = re.split(r'( · | → )', text)
    names = parts[::2]
    for keep in range(len(names) - 1, 0, -1):
        short = ''.join(parts[:2 * keep - 1]) + f' · +{len(names) - keep} more'
        if fits(short):
            return short
    return f'{names[0]} · +{len(names) - 1} more' if len(names) > 1 else text


class WrapLabel(ElideLabel):
    """A row's title or value: one line where it fits, else two (a row is tall enough for two
    lines), broken between words and never before a separator (' · ', ' → '). Only a text that two
    lines cannot hold ends in … (MenuRow.hover_text shows it whole)."""
    BREAK_BEFORE_NOT = ('·', '→')

    def __init__(self, text='', keep=0, parent=None, align=Qt.AlignmentFlag.AlignLeft):
        super().__init__(text, keep, parent)
        self.setAlignment(align | Qt.AlignmentFlag.AlignVCenter)

    def elided(self):
        return self.text().replace('\n', ' ') != self.full_text

    def one_line(self):
        """The width its text takes on one line."""
        self.ensurePolished()
        return self.fontMetrics().horizontalAdvance(self.full_text) + 1

    def two_lines(self):
        """The narrowest width that holds its text on two lines (one line's where it cannot break)."""
        self.ensurePolished()
        metrics, words = self.fontMetrics(), self.full_text.split(' ')
        widths = [max(metrics.horizontalAdvance(' '.join(words[:i])), metrics.horizontalAdvance(' '.join(words[i:])))
                  for i in range(1, len(words)) if words[i] not in self.BREAK_BEFORE_NOT]
        return min(widths, default=metrics.horizontalAdvance(self.full_text)) + 1

    def _elide(self):
        metrics, width = self.fontMetrics(), max(0, self.contentsRect().width())
        shown = self.full_text
        if metrics.horizontalAdvance(shown) > width:
            shown = self._split(metrics, width)
        if shown != self.text():
            QLabel.setText(self, shown)

    def _split(self, metrics, width):
        """The most even two lines that fit (the longer of the two as short as it can be; on a tie the
        longer line first), else the longest first line that fits and the rest ended in …."""
        words = self.full_text.split(' ')
        best = None
        for i in range(1, len(words)):
            if words[i] in self.BREAK_BEFORE_NOT:
                continue
            first, rest = ' '.join(words[:i]), ' '.join(words[i:])
            a, b = metrics.horizontalAdvance(first), metrics.horizontalAdvance(rest)
            if a <= width and b <= width and (best is None or (max(a, b), -a) < best[0]):
                best = ((max(a, b), -a), first + '\n' + rest)
        if best:
            return best[1]
        for i in range(len(words) - 1, 0, -1):
            first, rest = ' '.join(words[:i]), ' '.join(words[i:])
            if words[i] in self.BREAK_BEFORE_NOT or metrics.horizontalAdvance(first) > width:
                continue
            return first + '\n' + metrics.elidedText(rest, Qt.TextElideMode.ElideRight, width)
        return metrics.elidedText(self.full_text, Qt.TextElideMode.ElideRight, width)


class ValueLabel(WrapLabel):
    """A row's value: right-aligned, so every value ends at the column's edge (WrapLabel)."""

    def __init__(self, text='', keep=0, parent=None):
        super().__init__(text, keep, parent, Qt.AlignmentFlag.AlignRight)


class TitleValue(QWidget):
    """A row's title and its value side by side, the width shared so that neither is cut while two
    lines each can hold them: the title whole on one line where it can be (the value then on one line
    or two), else the title on two lines too; only a row too narrow for both on two lines cuts, the
    title keeping `keep` first (design-code 9)."""

    def __init__(self, title, value, keep, spacing, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.title, self.spacing = WrapLabel(title, keep, self), spacing
        self.value = ValueLabel(value, parent=self) if value else None

    def labels(self):
        return [self.title] + ([self.value] if self.value is not None else [])

    def sizeHint(self):
        height = max(label.sizeHint().height() for label in self.labels())
        if self.value is None:
            return QSize(self.title.one_line(), height)
        return QSize(self.title.one_line() + self.spacing + self.value.one_line(), height)

    def minimumSizeHint(self):
        height = max(label.minimumSizeHint().height() for label in self.labels())
        width = min(self.title.keep, self.title.one_line())
        return QSize(width + (self.spacing + min(self.value.keep, self.value.one_line()) if self.value else 0), height)

    def split(self, width):
        """(title, value) widths for `width` (value 0 without one)."""
        t1, t2 = self.title.one_line(), self.title.two_lines()
        if self.value is None:
            return width, 0
        room = width - self.spacing
        v1, v2 = self.value.one_line(), self.value.two_lines()
        for title, value in ((t1, v1), (t1, v2), (t2, v1), (t2, v2)):
            if title + value <= room:
                return (room - value, value) if value == v1 else (title, room - title)
        title = max(min(t2, self.title.keep), room - v2)
        return title, max(0, room - title)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.place()

    def event(self, event):
        if event.type() == QEvent.Type.LayoutRequest:      # a label's font came from the style sheet
            self.place()
            self.updateGeometry()
        return super().event(event)

    def place(self):
        title, value = self.split(self.width())
        self.title.setGeometry(0, 0, title, self.height())
        if self.value is not None:
            self.value.setGeometry(self.width() - value, 0, value, self.height())


# What a row's click does beyond the menu, by the ``opens`` its builder gives (SettingsMenu.row): the
# row's 'opens' property. The control channel (local_control) never clicks such a row and says this.
# A row's height in the settings sheet (docs/brand/design-code.md, "The settings sheet"); Post-processing's own
# are lower, so its rows fit a 1536x864 window (SettingsMenu.row_height)
ROW, POST_ROW = 48, 44
OPENS = {'dialog': 'opens a dialog', 'window': 'opens a window', 'explorer': 'opens Explorer',
         'browser': 'opens the web browser', 'download': 'starts a download', 'network': 'reaches the network',
         'address': 'opens a web address'}


def row_named(buttons, text):
    """The first of ``buttons`` titled ``text`` (its 'title' property), else the first whose accessible
    name starts with it (rows titled otherwise): Anime is not taken for Anime HDR listed above it."""
    buttons = list(buttons)
    exact = next((b for b in buttons if b.property('title') == text), None)
    return exact or next((b for b in buttons if b.accessibleName().startswith(text)), None)


class KeyboardRing:
    """The sheet's focus cue (design-code 2): a 2 px FOCUS_RING round a row that has keyboard focus
    (Tab, the arrows, a page's own refocus), never after a click, so it is told apart from the
    pointer's hover. Drawn just inside the row: the rows touch, and none is yellow."""
    RING = 2
    _keyboard = False

    def focusInEvent(self, event):
        self._keyboard = event.reason() != Qt.FocusReason.MouseFocusReason
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event):
        self._keyboard = False
        super().focusOutEvent(event)
        self.update()

    def ring_shown(self):
        return self._keyboard

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._keyboard:
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QPen(QColor(T.FOCUS_RING), self.RING))
            half = self.RING / 2
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(half, half, -half, -half), 4, 4)


class SheetButton(KeyboardRing, QPushButton):
    """A sheet button that is not a row (a switch row's options chevron)."""


class MenuRow(KeyboardRing, QPushButton):
    """A settings row; hovering one with cut-off text shows the full text, above the row's
    own tooltip when it has one (a value that says why must stay readable). ``row_keys``: the
    row's own keys while it has focus, {(key, modifiers): callback} (the Playlist page's Delete
    and Alt+Up / Alt+Down); the menu and the player's shortcuts leave them to it."""
    row_keys = None

    def row_key(self, event):
        """The callback of this row's own key ``event``, or None."""
        if not self.row_keys:
            return None
        modifiers = event.modifiers().value & ~Qt.KeyboardModifier.KeypadModifier.value
        return self.row_keys.get((event.key(), modifiers))

    def keyPressEvent(self, event):
        callback = self.row_key(event)
        if callback is not None:
            if not event.isAutoRepeat() or event.key() != Qt.Key.Key_Delete:
                callback()
            return
        super().keyPressEvent(event)

    def hover_text(self):
        labels = self.findChildren(ElideLabel)
        full = ' · '.join(l.full_text for l in labels if l.full_text) if any(l.elided() for l in labels) else ''
        return '\n\n'.join(text for text in (full, self.toolTip()) if text)

    def event(self, event):
        if event.type() == QEvent.Type.ToolTip:
            text = self.hover_text()
            if text and text != self.toolTip():
                QToolTip.showText(event.globalPos(), text, self)
                return True
        return super().event(event)


class MenuScroll(QScrollArea):
    """The sheet's scroll area. A row brought into view (the arrows, Tab, a re-render's refocus)
    also clears the fold cue: QScrollArea.ensureWidgetVisible leaves a row alone that is in the
    viewport, even under the cue."""
    fold_cue = None

    def reveal(self, widget):
        self.ensureWidgetVisible(widget)
        cue, body = self.fold_cue, self.widget()
        if cue is None or body is None or not body.isAncestorOf(widget) or not cue.more_below():
            return
        bar = self.verticalScrollBar()
        bottom = widget.mapTo(body, QPoint(0, widget.height())).y()
        clear = bar.value() + self.viewport().height() - cue.cue_height()
        if bottom > clear:
            bar.setValue(bar.value() + bottom - clear)

    def focusNextPrevChild(self, forward):
        moved = super().focusNextPrevChild(forward)
        focus = QApplication.focusWidget() if self.window().isActiveWindow() else self.window().focusWidget()
        if moved and focus is not None:
            self.reveal(focus)
        return moved


class FoldCue(QWidget):
    """The cue that a menu page goes on below the sheet's edge (design-code 9): over the bottom
    of the scroll area's viewport, the rows fade into the sheet's surface above a chevron, while
    rows lie below; at the end of the page it is gone. It follows the scroll bar, so it follows the
    keyboard too (a row focused with the arrows is scrolled into view with room to spare above the
    cue: QScrollArea.ensureWidgetVisible's 50 px). Transparent to the mouse: the row under it still
    takes clicks and the wheel. Both desktop players' sheets have it (SettingsMenu.FOLD_CUE): it also
    hides the top of a row cut by the sheet's edge (a two-line value)."""
    HEIGHT = 32         # px at 1x: the fade's height, a 16 px chevron at its foot
    GLYPH = 16          # inline glyph size (design-code 5)

    def __init__(self, scroll):
        super().__init__(scroll)    # made after the viewport, so drawn over it
        self.scroll = scroll
        self.k = 1.0
        self.setObjectName('foldCue')
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        bar = scroll.verticalScrollBar()
        bar.valueChanged.connect(self.follow)
        bar.rangeChanged.connect(self.follow)
        scroll.viewport().installEventFilter(self)
        self.hide()

    def set_scale(self, k):
        self.k = k
        self.follow()

    def cue_height(self):
        return min(self.scroll.viewport().height(), max(1, round(self.HEIGHT * self.k)))

    def more_below(self):
        bar = self.scroll.verticalScrollBar()
        return bar.maximum() > 0 and bar.value() < bar.maximum()

    def follow(self, *_):
        """Shown, at the viewport's foot, while rows lie below it; hidden at the end."""
        if not self.more_below():
            self.hide()
            return
        view = self.scroll.viewport().geometry()
        height = self.cue_height()
        rect = QRect(view.left(), view.bottom() + 1 - height, view.width(), height)
        if rect != self.geometry():
            self.setGeometry(rect)
        self.show()
        self.update()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Resize:
            self.follow()
        return False

    def paintEvent(self, event):
        painter = QPainter(self)
        fade = QLinearGradient(0, 0, 0, self.height())
        surface = QColor(T.SURFACE_RAISED)
        clear = QColor(surface)
        clear.setAlpha(0)
        fade.setColorAt(0.0, clear)
        fade.setColorAt(0.6, surface)
        fade.setColorAt(1.0, surface)
        painter.fillRect(self.rect(), fade)
        size = max(1, round(self.GLYPH * self.k))
        glyph = icons.icon('mdi6.chevron-down', color=T.TEXT_SECONDARY).pixmap(size, size)
        glyph.setDevicePixelRatio(1)
        painter.drawPixmap((self.width() - size) // 2, self.height() - size, size, size, glyph)
        painter.end()


PARENT_PAGES = {'subtitle_more': 'subtitles', 'sub_delay': 'subtitles', subtitle_size.PAGE: subtitle_size.PARENT,
                'sub_second': 'subtitles', subtitle_text.PAGE: subtitle_text.PARENT, 'sub_mode': 'subtitles',
                'denoise': 'post', 'deband': 'post',
                'artifacts': 'post', 'levels': 'post',
                'motion': 'post', 'sharpen': 'post', 'dither': 'post', 'deinterlace': 'post',
                'gpufit': 'post', 'shaders': 'post',
                **rescale_pipeline.PAGE_PARENTS, **youtube_audio.PARENTS}
PAGE_TITLES = {'subtitles': 'Subtitles/CC', 'subtitle_more': 'More languages', 'sub_delay': 'Subtitle delay',
               subtitle_size.PAGE: subtitle_size.TITLE, 'sub_second': 'Second subtitles',
               subtitle_text.PAGE: subtitle_text.TITLE, 'sub_mode': 'Subtitle mode',
               'speed': 'Playback speed',
               'quality': 'Quality', 'post': 'Post-processing', 'deband': 'Debanding',
               'denoise': 'Noise reduction', 'artifacts': 'Artifact removal', 'motion': 'Motion',
               'sharpen': 'Sharpening',
               'dither': 'Dithering', 'deinterlace': 'Deinterlacing', 'gpufit': 'Fit to this GPU',
               'shaders': 'Your shaders', 'levels': 'Brightness and colour',
               **rescale_pipeline.PAGE_TITLES, **youtube_audio.TITLES}
DEBANDER_NAMES = {'Auto': 'Auto', 'Deband · compressed video': 'Deband · compressed',
                  'Deband · detail-preserving': 'Deband · detail', 'mpv built-in': 'mpv built-in'}
RESTORER_NAMES = {'Auto': 'Auto', 'Restore · compressed video': 'Restore · compressed',
                  'Restore · detail-preserving': 'Restore · detail'}
# The Post-processing pages (design 10 R5): picture_rows() is their one definition. Both Qt gear
# menus render it, and the browser's in-page menu receives it (menu_page, browser_bridge).
# refresh_picture() re-renders an open one when its rows changed (resizes, Auto picks arriving).
# Rescale is one switch: its choices (the bands, the chain per band, chroma, the Double
# model) are the Rescale pipeline editor's, behind the switch's chevron (design 11.18). The desktop
# players' gear menus open its window (pipeline_editor); the browser's in-page menu gets its pages
# (PIPELINE_PAGES, rescale_pipeline.menu_rows) from the same model.
PICTURE_PAGES = ('post', 'deinterlace', 'denoise', 'artifacts', 'deband', 'levels', 'motion', 'sharpen',
                 'dither', 'gpufit', 'shaders')
PIPELINE_PAGES = rescale_pipeline.PAGES


# Denoise's Temporal switch (docs/plugins/denoise.md): one per strength, off by default.
DENOISE_TEMPORAL_TIP = ('Temporal makes the picture steadier and a little cleaner at either level, moving areas and '
                        'scene cuts included. It adds no delay. It does not run with a Dolby '
                        'Vision full enhancement layer, nor on a GPU with too little video memory for it.')


def view_of(p):
    """The window's Picture size and Screenshots (local_view.feature_of), None without them. local_view imports
    this module: it is imported here when first asked."""
    from .local_view import feature_of
    return feature_of(p)


def signin_of(p):
    """The YouTube window's Browser sign-in (local_ytdlp.signin_of), None elsewhere; imported when first asked, as
    view_of."""
    from .local_ytdlp import signin_of
    return signin_of(p)


def kept_line(choice):
    """The status line of a switch's page while the switch is off (Noise reduction, Artifact
    removal, Debanding, Motion, Sharpening): nothing runs, and the choice ticked on the page is kept for
    when it is turned on (design 10.0 R2). Not "again": it may never have run."""
    return f'Off: nothing runs. Turned on, it uses {choice}.'


# The player keys (design 11.3), one table for both players and the browser page
# action id -> (label, group, default keys as portable text, the
# first is the one hints name). local_keys.window_actions takes the Local Player's labels and
# default keys from here (its keys are configurable); the YouTube window binds YOUTUBE_ACTIONS
# with these keys and the same OSD texts.
KEY_TABLE = {
    'pause': ('Play / pause', 'Playback', ('K', 'Space')),
    'back_5': ('Back 5 s', 'Playback', ('Left',)),
    'forward_5': ('Forward 5 s', 'Playback', ('Right',)),
    'back_10': ('Back 10 s', 'Playback', ('J',)),
    'forward_10': ('Forward 10 s', 'Playback', ('L',)),
    'back_60': ('Back 1 min', 'Playback', ('Ctrl+Left',)),
    'forward_60': ('Forward 1 min', 'Playback', ('Ctrl+Right',)),
    'start_over': ('Start over', 'Playback', ('Home',)),
    'previous_chapter': ('Previous chapter', 'Playback', ('PgUp',)),
    'next_chapter': ('Next chapter', 'Playback', ('PgDown',)),
    'previous_frame': ('Previous frame', 'Playback', (',',)),
    'next_frame': ('Next frame', 'Playback', ('.',)),
    'up_next_now': ('Play Up next now', 'Playback', ('N',)),
    # The local player's speed keys follow mpv's ([ ] Backspace), along the
    # inline control's steps (local_speed.STEPS).
    'speed_down': ('Slower', 'Playback', ('[',)),
    'speed_up': ('Faster', 'Playback', (']',)),
    'speed_reset': ('Normal speed', 'Playback', ('Backspace',)),
    'seek_percent': ('Jump to 0 %, 10 % … 90 %', 'Playback', tuple('0123456789')),
    'media_toggle': ('Play / pause (media key)', 'Playback', ('Toggle Media Play/Pause',)),
    'media_play': ('Play (media key)', 'Playback', ('Media Play',)),
    'media_pause': ('Pause (media key)', 'Playback', ('Media Pause',)),
    'volume_up': ('Volume up', 'Audio', ('Up',)),
    'volume_down': ('Volume down', 'Audio', ('Down',)),
    'mute': ('Mute', 'Audio', ('M',)),
    'next_audio': ('Next audio track', 'Audio', ('A',)),
    # '=' and '+' match with Shift too (key_id): German Shift+0, US Shift+=.
    'audio_later': ('Audio delay +10 ms', 'Audio', ('Ctrl+=', 'Ctrl++')),
    'audio_earlier': ('Audio delay −10 ms', 'Audio', ('Ctrl+-',)),
    'captions': ('Subtitles on/off', 'Subtitles', ('C',)),
    'next_subtitles': ('Next subtitle track', 'Subtitles', ('S',)),
    'second_subtitles': ('Next second subtitles', 'Subtitles', ('Shift+S',)),
    'subtitles_earlier': ('Subtitle delay −100 ms', 'Subtitles', ('Z',)),
    'subtitles_later': ('Subtitle delay +100 ms', 'Subtitles', ('X',)),
    # Subtitles ▸ Size and position (subtitle_size.steps); '+' also matches Shift++ (local_features.key_id).
    'subtitles_larger': ('Subtitles larger', 'Subtitles', ('=', '+')),
    'subtitles_smaller': ('Subtitles smaller', 'Subtitles', ('-',)),
    'subtitles_higher': ('Subtitles higher', 'Subtitles', ('Shift+Up',)),
    'subtitles_lower': ('Subtitles lower', 'Subtitles', ('Shift+Down',)),
    'compare': ('Compare with the original', 'Picture', ('B',)),
    # Screenshots and Picture size (local_view: the local player's view feature binds them, and the YouTube window's)
    'screenshot': ('Screenshot', 'Picture', ('Ctrl+S',)),
    'screenshot_plain': ('Screenshot without subtitles', 'Picture', ('Ctrl+Shift+S',)),
    'screenshot_pair': ('Screenshots original and processed', 'Picture', ('Alt+S',)),
    'picture_size': ('Next picture size', 'Picture', ('W',)),
    'open_file': ('Open file…', 'Files', ('Ctrl+O',)),
    'open_folder': ('Open folder…', 'Files', ('Ctrl+F',)),   # VLC's; mpv has none
    # Ctrl+L as in a browser's address bar and the YouTube window's Open URL… (design 11.15).
    'open_url': ('Open URL…', 'Files', ('Ctrl+L',)),
    'close_file': ('Close file', 'Files', ('Ctrl+W',)),
    'undo_remove': ('Undo remove', 'Files', ('Ctrl+Z',)),
    'previous_file': ('Previous file', 'Files', ('Shift+P',)),
    'next_file': ('Next file', 'Files', ('Shift+N',)),
    'media_previous': ('Previous file (media key)', 'Files', ('Media Previous',)),
    'media_next': ('Next file (media key)', 'Files', ('Media Next',)),
    'fullscreen': ('Full screen', 'Window', ('F', 'F11')),
    'theater': ('Theater mode', 'Window', ('T',)),
    'info': ('Playback info', 'Window', ('I',)),
    'shortcuts': ('Keyboard shortcuts…', 'Window', ()),
    'user_guide': ('User guide', 'Window', ('F1',)),
    # The seven menus (local player), in the control bar's order.
    'menu_audio': ('Audio menu', 'Window', ('Ctrl+1',)),
    'menu_subtitles': ('Subtitles menu', 'Window', ('Ctrl+2',)),
    'menu_queue': ('Playlist menu', 'Window', ('Ctrl+3',)),
    'menu_video': ('Video menu', 'Window', ('Ctrl+4',)),
    'menu_display': ('HDR menu', 'Window', ('Ctrl+5',)),
    'menu_post': ('Post-processing menu', 'Window', ('Ctrl+6',)),
    'menu_copy': ('Processed copy menu', 'Window', ('Ctrl+7',)),
    # mpv's Shift+T (its T, ontop: T is Theater here) and Alt+0 / Alt+1 / Alt+2 (window-scale).
    'on_top': ('Always on top', 'Window', ('Shift+T',)),
    'size_50': ('Window size 50 %', 'Window', ('Alt+0',)),
    'size_100': ('Window size 100 %', 'Window', ('Alt+1',)),
    'size_200': ('Window size 200 %', 'Window', ('Alt+2',)),
    'size_fit': ('Window size: fit the screen', 'Window', ()),
    'escape': ('Cancel Up next · exit full screen', 'Window', ('Esc',)),
}
# What the YouTube window has of them: one stream (no files; the audio delay keys move the output's delay); Up next,
# Next and Previous through a page's playlist (player_next); Ctrl+O / Ctrl+L open a file / a URL there, and F11 and
# Esc stay its QShortcuts.
YOUTUBE_ACTIONS = ('pause', 'back_5', 'forward_5', 'back_10', 'forward_10', 'back_60', 'forward_60', 'start_over',
                   'previous_chapter', 'next_chapter', 'previous_frame', 'next_frame', 'up_next_now', 'speed_down',
                   'speed_up', 'speed_reset', 'seek_percent', 'volume_up', 'volume_down', 'mute', 'next_audio',
                   'audio_later', 'audio_earlier', 'captions', 'next_subtitles', 'second_subtitles', 'subtitles_earlier',
                   'subtitles_later', 'subtitles_larger', 'subtitles_smaller', 'subtitles_higher', 'subtitles_lower',
                   'compare', 'screenshot', 'screenshot_plain', 'screenshot_pair', 'picture_size', 'previous_file',
                   'next_file', 'fullscreen', 'theater', 'info', 'on_top', 'size_50', 'size_100', 'size_200', 'size_fit',
                   'escape')
# ... and the page's (the status 'keys'): all but the window's own, Always on top, what plays next in the window
# (a page's playlist there; in the page YouTube's own keys go to the page), the audio delay's Ctrl+= and Ctrl+-
# (the browser's zoom in the page) and the window sizes (in the page its player's box sets the size). In the page the
# picture keeps the browser's place among the windows (attached_overlay).
WINDOW_ACTIONS = ('on_top', 'up_next_now', 'previous_file', 'next_file', 'escape', 'audio_later', 'audio_earlier',
                  'size_50', 'size_100', 'size_200', 'size_fit')
PAGE_ACTIONS = tuple(action for action in YOUTUBE_ACTIONS if action not in WINDOW_ACTIONS)


def osd_literal(text):
    """Outside text (a title, a track or file name) as show-text prints it: mpv expands
    ${...} in show-text, and $$ is a literal $."""
    return str(text).replace('$', '$$')


def precise_clock(seconds):
    """0:52:03.125 (frame stepping needs milliseconds)."""
    try:
        seconds = max(0.0, float(seconds))
    except (TypeError, ValueError):
        return '?'
    whole = int(seconds)
    millis = int(round((seconds - whole) * 1000))
    if millis == 1000:
        whole, millis = whole + 1, 0
    return f"{whole // 3600}:{whole // 60 % 60:02d}:{whole % 60:02d}.{millis:03d}"


SUBTITLE_DELAY_NOTE = ('Positive values show subtitles later: use it when they come before the speech. '
                       'It stays for the next files until the player closes.')


def subtitle_delay_rows(p):
    """The Subtitle delay page below its back row, as data: both players' gear menus and the
    browser's render it. The note, the delay now with its keys, then steps and Reset; a 'delay'
    row's 'step' is the seconds it adds (None: back to 0)."""
    keys = ' / '.join(k for k in (p.key_text('subtitles_earlier'), p.key_text('subtitles_later')) if k)
    rows = [{'kind': 'note', 'text': SUBTITLE_DELAY_NOTE},
            {'kind': 'section', 'text': f'Now {delay_text(p.subtitle_delay())}' + (f' · {keys}: 100 ms' if keys else '')}]
    for ms in (-1000, -100, 100, 1000):
        label = (f'{ms // 1000:+d} s' if abs(ms) >= 1000 else f'{ms:+d} ms').replace('-', '\u2212')
        rows.append({'kind': 'delay', 'title': label, 'step': ms / 1000})
    rows.append({'kind': 'delay', 'title': 'Reset', 'step': None})
    return rows


# Subtitles ▸ Second subtitles and Subtitle mode, each one definition for both players' gear menus and the browser's
# in-page menu: (title, glyph, the browser action of its rows' changes). A pick returns to the Subtitles page.
SECOND_SUBTITLES = ('Second subtitles', 'format-vertical-align-top', 'secondSubtitles')
SUBTITLE_MODE = ('Subtitle mode', 'translate', 'subtitleMode')


def second_subtitles_value(p):
    """The Subtitles page's Second subtitles row: the track shown at the top (its short name), or Off."""
    track = p.second_track()
    return p.second_name(track, short=True) if track is not None else 'Off'


def second_subtitle_rows(p):
    """The Second subtitles page below its back row, as data: a note with the key, Off, then the tracks the second
    subtitles can show (PlayerWindow.secondary_tracks), the one shown checked; each row's change is the track."""
    key = p.key_text('second_subtitles')
    rows = [{'kind': 'note', 'text': 'Shown at the top, alongside the main subtitles' + (f' ({key})' if key else '')
             + ". Image subtitles sit at the picture's top edge."}]
    for track_id, name in (('no', 'Off'), *((t['id'], p.second_name(t)) for t in p.secondary_tracks())):
        rows.append({'kind': 'choice', 'title': name, 'value': '', 'checked': p.secondary_sid == track_id,
                     'change': track_id, 'next': 'subtitles'})
    return rows


# What started a video handed over from YouTube's page: how YouTube showed its captions, whatever the mode.
AS_ON_YOUTUBE = 'as on YouTube'


def subtitle_outcome(p):
    """What started the open video's subtitles (PlayerWindow.subtitle_outcome, recorded when it ran): 'English',
    'English · Forced', 'off for this video', 'no subtitles', 'resumed', 'kept your choice', 'your choice', 'as on
    YouTube', 'German not offered here', 'waiting for its tracks'; 'next file' ('next video') when the mode was changed
    since; '' before it ran. Under Off only a hand-over's 'as on YouTube', which no mode decides: the Off mode's own
    off, a pick and a resume are its name's."""
    mode, outcome = p.subtitle_outcome or (None, None)
    if not p.loaded or outcome is None:
        return ''
    if p.subtitle_mode == 'off':
        return outcome if outcome == AS_ON_YOUTUBE else ''
    if mode != p.subtitle_mode:
        return f'next {p.ITEM_NAME}'
    if isinstance(outcome, str):
        return outcome
    track = next((t for t in p.media_tracks if t.get('type') == 'sub' and t.get('id') == outcome), {})
    code = str(track.get('lang') or '')
    name = language_name(code) if code and language(code) not in ('', 'und', 'mis', 'zxx', 'mul') else ''
    name = name or f'Track {outcome}'
    return f'{name} · Forced' if track.get('forced') else name


def subtitle_mode_value(p):
    """'Auto · English', 'Auto · kept your choice', 'Always · next file', 'Off · as on YouTube' (design 10 R1): the
    mode and what started the open video, whatever the mode."""
    name = SUBTITLE_MODES.get(p.subtitle_mode, 'Auto')
    outcome = subtitle_outcome(p)
    return f'{name} · {outcome}' if outcome else name


def subtitle_mode_rows(p):
    """The Subtitle mode page below its back row, as data: the note (the player's own words after the rule's,
    PlayerWindow.MODE_NOTE), then Auto, Always, Forced only and Off, the chosen one checked with what it did for the
    open video; each row's change is the mode."""
    note = ('Which subtitles start automatically. Auto: forced subtitles, or full subtitles when the audio is not in '
            'your language.' + (f' A new mode applies from the next {p.ITEM_NAME}; Off also turns them off now.'
                                if p.loaded else ''))
    rows = [{'kind': 'note', 'text': ' '.join(text for text in (note, p.MODE_NOTE) if text)}]
    outcome = subtitle_outcome(p)
    for mode, name in SUBTITLE_MODES.items():
        rows.append({'kind': 'choice', 'title': name, 'value': outcome if p.subtitle_mode == mode else '',
                     'checked': p.subtitle_mode == mode, 'change': mode, 'next': 'subtitles'})
    return rows


def subtitle_page_rows(p):
    """The Subtitles page's rows below its tracks, both players, in the local player's order, as (title, glyph,
    value, page): Second subtitles (Shift+S) while a video is open, Size and position (= / -, Shift+Up / Shift+Down),
    Text style, Subtitle delay (Z / X) and Subtitle mode; and its slider Brightness in HDR (display_menu)."""
    rows = [(*SECOND_SUBTITLES[:2], second_subtitles_value(p), 'sub_second')] if p.loaded else []
    rows += [(subtitle_size.TITLE, subtitle_size.GLYPH, subtitle_size.value(p.subtitle_style), subtitle_size.PAGE),
             (subtitle_text.TITLE, subtitle_text.GLYPH, subtitle_text.value(p.subtitle_text), subtitle_text.PAGE),
             ('Subtitle delay', 'timer-outline', delay_text(p.subtitle_delay()), 'sub_delay'),
             (*SUBTITLE_MODE[:2], subtitle_mode_value(p), 'sub_mode')]
    return rows, display_menu.sub_white_slider(p)


def subtitle_page(p, page):
    """Second subtitles, Text style or Subtitle mode for the browser's in-page menu: {title, parent, action, value,
    glyph, rows}, 'value' and 'glyph' its row on the Subtitles page."""
    if page == subtitle_text.PAGE:
        return subtitle_text.page(p.subtitle_text)
    (title, glyph, action), value, rows = ((SECOND_SUBTITLES, second_subtitles_value(p), second_subtitle_rows(p))
                                           if page == 'sub_second' else
                                           (SUBTITLE_MODE, subtitle_mode_value(p), subtitle_mode_rows(p)))
    return {'title': title, 'parent': 'subtitles', 'action': action, 'value': value, 'glyph': glyph, 'rows': rows}

# Motion's levels (docs/plugins/motion.md): what each shows, by its effect. Each player adds its own default
# (the Motion row's and page's tip: motion_menu()['tip'], PlayerWindow.motion_tip).
MOTION_TIP = ('Motion makes movement smoother when the display is faster than the video. '
              'Remove judder shows every frame for the same time (24 fps on a 60 Hz display) and keeps the film '
              'look; Partial makes motion smoother part of the way; Smooth makes it fully smooth. Scene cuts '
              'stay cuts. Sound and subtitles follow one frame later.')
MOTION_HINTS = {'Remove judder': 'film look', 'Partial': '', 'Smooth': ''}
MOTION_RATE_TIP = ("How many pictures a second Partial and Smooth show: steps that divide the display's rate, "
                   "at least 1.5 times the video's. Fewer take less of the GPU.")
# Fit to this GPU (luxacris.quality_tiers, design 11.20): what each choice does.
GPU_FIT_TIP = ('Auto steps down only when frames would drop on this GPU, giving up the least that is enough: '
               'first blue noise in place of error diffusion at 10 bits, then Denoise without '
               'Temporal, Restore luma only, Restore off, Double Movie in place of Double Max, Double Stream in place '
               'of Double Movie, Upscale in place of Double, and last Sharpen off and '
               'mpv built-in in place of Deband. Each step is shown in its row and in the I overlay, and remembered for this '
               'GPU and driver, and on battery or energy saver for that power source. Keep my choices never steps down; frames may then drop, and this row says so.')
GPU_FIT_HINTS = {'Auto': 'steps down when frames would drop', 'Keep my choices': 'frames may drop'}


def auto_pick(name, value):
    """The Auto row's value on a choice page: what Auto picked ('Deband compressed'),
    taken from the Post-processing row value 'Auto · Deband compressed'."""
    return value.removeprefix('Auto · ') if name == 'Auto' and isinstance(value, str) and value.startswith('Auto · ') else ''


# Brightness, Contrast and Saturation (luxacris.levels): a row on Post-processing opening their page of three
# sliders, each step shown on the picture while the handle is dragged.
LEVEL_TITLES = {'brightness': 'Brightness', 'contrast': 'Contrast', 'saturation': 'Saturation'}
LEVELS_TIP = ('Brightness, Contrast and Saturation of the picture as it is shown, after scaling, HDR video included. '
              "They work in the video's own colours: on an HDR display SDR video changes as on an SDR display, "
              'relative to the SDR white, and raising them can make whites brighter than SDR white. The browser '
              "extension's popup on other sites has the same three with the same values; there the browser cuts off "
              'colours below black and above white first.')


def levels_value(values, off):
    """The Brightness and colour row's value (and the I overlay's line): the levels away from no change by name
    ('Brightness +5 · Contrast 110 %'), else 'No change'; with `off` (PictureMixin.levels_status), why they do
    not run."""
    changed = [f'{LEVEL_TITLES[key]} {level_text(key, value)}' for key, value in values.items()
               if value != LEVELS[key][3]]
    return ' · '.join(changed + ([off] if off else [])) if changed else 'No change'


def level_row(key, value, off):
    """A level's slider row on their page: its steps (config.LEVELS), labelled at the ends and at no change; its
    value the level and, where it would change the picture but does not run, why (`off`). 'live': each step
    shows on the picture while the handle is dragged (PictureMixin.preview_picture); a pick saves it."""
    low, high, step, neutral = LEVELS[key]
    title = LEVEL_TITLES[key]
    said = level_text(key, value) + (f' · {off}' if off and value != neutral else '')
    return {'kind': 'slider', 'title': title, 'value': said, 'tip': PICTURE_TIPS[title], 'live': True,
            'steps': [{'label': level_text(key, v) if v in (low, neutral, high) else '', 'title': level_text(key, v),
                       'checked': v == value, 'enabled': True, 'tip': '', 'change': {key: v}}
                      for v in range(low, high + 1, step)]}


# The Post-processing rows' tooltips: the same in every menu and on the YouTube player's
# Advanced window controls.
PICTURE_TIPS = {
    'Noise reduction': 'Denoise reduces video noise and adapts to each video by itself. Keeps grain: takes out '
                       'camera noise, keeps the character of film grain and leaves clean video nearly untouched. '
                       'Removes grain: takes out much of the film grain and heavy noise, and softens fine texture '
                       'and moving detail. Temporal, for either, makes the picture steadier and adds no '
                       'delay. With a Dolby Vision full enhancement layer it runs on the picture with the layer '
                       'added, without Temporal. Not applied to Dolby Vision '
                       'profile 7 whose enhancement layer could not be identified, 4:4:4 and RGB video, 4:2:2 '
                       'video decoded by the GPU, video deeper than 12 bits or pictures smaller than 16×16.',
    'Deinterlacing': 'Auto deinterlaces frames marked interlaced (DVDs, 1080i Blu-rays and TV recordings); '
                     'progressive video is left alone, and so is a local file whose frames are marked interlaced '
                     'while its picture is progressive (checked when it starts playing). Off shows interlaced '
                     'video combed.',
    'Artifact removal': 'Restore cleans up blocking, ringing and mosquito noise in compressed video. Auto picks per '
                        'video from its codec, bitrate and release name and leaves good sources alone. Not applied '
                        'where a Dolby Vision full enhancement layer is added or could not be identified, nor '
                        'to 4:4:4 and RGB video; 4:2:2 restores luma only.',
    'Debanding': 'Deband smooths banding in gradients such as skies and dark walls. Auto picks a preset, or none, '
                 "from the source's quality. Where the Deband shader cannot run (4:4:4, RGB, or a "
                 'Dolby Vision full enhancement layer added or not identified) debanding is off; no other '
                 'debander is substituted.',
    'Rescale': 'Scales the picture to the window. By default: shown smaller, Downscale; enlarged up to 1.6×, '
               'Upscale; enlarged more, Double to twice the size, then Downscale to the window up to 2× or Upscale '
               'beyond. Where this GPU is too slow for Double, Fit to this GPU puts Upscale in its place and the '
               'row says so. Double does not run where a Dolby Vision full enhancement layer is added or could not '
               'be identified. Off scales plainly, as Compare original shows it. The arrow opens the Rescale '
               'pipeline: where Double starts, the scaler below and from 1×, the chroma upscaler and the Double '
               'model.',
    'Motion': MOTION_TIP,
    'Sharpening': "Sharpen crisps edges and detail at the screen's resolution without halos, leaving flat "
                  'areas, grain and compression noise alone. Auto sharpens streams, and a local file where it measured '
                  'that Sharpen helps its kind of source (compressed, or a high-quality SDR one enlarged about 2×). '
                  'PQ video (HDR10, Dolby Vision) on an HDR output gets a lighter amount of its own (HDR amount).',
    'Dithering': "How the picture is reduced to the display's bit depth. Auto: error diffusion (the Dither "
                 'shader) for video up to 30 fps on 8-bit output, and on 10-bit output where mpv\'s output '
                 'stages are 32-bit float, up to 60 pictures a second; otherwise temporal blue noise.',
    'Fit to this GPU': GPU_FIT_TIP,
    'Your shaders': ('mpv shaders of your own: each runs where you place it (Source, in place of Double, after '
                     'scaling, or on the output), after a check on this GPU. One that cannot run stays off and says why.'),
    'Compare original': 'Shows the original picture with every effect off. Turn it off again to bring them back.',
    'Brightness and colour': LEVELS_TIP,
    'Brightness': 'Lifts or lowers the whole picture: each step adds a hundredth of white.',
    'Contrast': ('Spreads the tones away from mid-grey, or brings them closer, and leaves the colours as they are: '
                 '100 % changes nothing.'),
    'Saturation': "Less or more colour: 0 % is black and white, 100 % the video's own colour.",
}


def picture_rows(p, page, state=None):
    """The rows of Post-processing page `page` below its back row, as data: the one
    definition the Qt gear menus render (SettingsMenu.fill_picture) and the browser's
    in-page menu receives (browser_bridge, 'menu'). Values say what is in effect for this
    video (design 10 R1/R2): an Auto pick, whether a switch that is on runs, or why not.

    Each row is a dict with 'kind':
    - 'toggle': a switch (title, value, checked, change, page: its options page or None, tip);
    - 'link': opens `page` (title, value, tip);
    - 'choice': a radio row (title, value, checked, change, stay: keep this page open, tip; enabled: False
      on a row that cannot help for this video, greyed with its reason as the tip);
    - 'compare': Compare original, a switch (title, value: its key, checked, tip);
    - 'section': a status or heading line (text).
    `change` is a set_picture() dict (browser_protocol.PICTURE allowlists every key)."""
    state = p.picture_state() if state is None else state
    if page in PIPELINE_PAGES:
        return rescale_pipeline.menu_rows(p.rescale_policy, state['pipeline'], page)
    values = state['values']
    rows = []

    def tip(title):
        return PICTURE_TIPS.get(title, '')

    def section(text):
        if text:
            rows.append({'kind': 'section', 'text': text})

    def switch(title, value, checked, change, page, tip):
        # The value says what the step does for this video (design 10 R2): off, with nothing running, the row has
        # none; its page ticks the choice kept (kept_line).
        rows.append({'kind': 'toggle', 'title': title, 'value': switch_value(checked, value), 'checked': checked,
                     'change': change, 'page': page, 'tip': tip})

    def toggle(title, key, page=None):
        switch(title, values[key], state[key], {key: not state[key]}, page, tip(title))

    def link(title, value, page):
        rows.append({'kind': 'link', 'title': title, 'value': value, 'page': page, 'tip': tip(title)})

    def choice(title, checked, change, value='', stay=False, hint='', tip='', reason=None):
        # `reason`: why it cannot be taken now (picture_status.Reason): greyed, saying it (design 10 R6)
        rows.append({'kind': 'choice', 'title': title, 'value': value, 'checked': bool(checked), 'change': change,
                     'stay': stay, 'tip': tip or hint, **(reason.row() if reason else {})})

    if page == 'post':
        # In pipeline order (config.PIPELINE, design 11.12): Deinterlacing, Noise reduction, Artifact
        # removal, Debanding, Rescale, tone mapping, Motion, Sharpening, Dithering last. The Tone mapping and
        # Output lines are the YouTube player's (PlayerWindow.SIGNAL_LINES): what its HDR output
        # page sets, said where the browser's older menus and the stats look for it.
        presets = getattr(p, 'presets', None)
        if presets is not None:     # the preset in effect: its pages are fetched when shown
            rows.append({'kind': 'link', 'title': preset_menu.ROW, 'value': presets.row_value(), 'page': 'presets',
                         'tip': preset_menu.ROW_TIP})
        link('Deinterlacing', values['deinterlace'], 'deinterlace')
        toggle('Noise reduction', 'denoise', page='denoise')
        toggle('Artifact removal', 'artifacts', page='artifacts')
        toggle('Debanding', 'deband', page='deband')
        toggle('Rescale', 'rescale', page='pipeline')
        section(state['scaling'])
        section(state['tone'])
        # Brightness, Contrast and Saturation on the picture as shown (after scaling and tone mapping): their page
        link('Brightness and colour', levels_value({key: state[key] for key in LEVELS}, state['levelsOff']), 'levels')
        # Motion's switch is its Off; turned on, it puts back the mode kept while off (motionMode). Following Auto it
        # shows the level Auto gives (off with nothing playing), and either way it chooses in Auto's place.
        motion_on = state['motionOn']
        switch('Motion', values['motion'], motion_on, {'motion': 'Off' if motion_on else state['motionMode']}, 'motion',
               state['motionMenu']['tip'])
        toggle('Sharpening', 'sharpen', page='sharpen')
        link('Dithering', values['dither'], 'dither')
        link('Fit to this GPU', values['gpuFit'], 'gpufit')
        # Your shaders (design 11.32): their own window in the desktop players, a page of lines in the browser's
        link('Your shaders', values['shaders'], 'shaders')
        section(state['output'])
        section(state['renderer'])
        # The Local Player's keys are configurable: the one bound now.
        rows.append({'kind': 'compare', 'title': 'Compare original', 'value': p.key_text('compare'),
                     'checked': bool(state.get('compare')), 'tip': tip('Compare original')})
    elif page == 'deinterlace':
        for name in state['deinterlacers']:
            choice(name, state['deinterlace'] == name, {'deinterlace': name}, auto_pick(name, values['deinterlace']))
        section(state['deinterlaceStatus'])
    elif page == 'denoise':
        # Two settings: the level (keeps or removes grain; choosing one turns Denoise on), and Temporal, a
        # switch of its own for either level that shows and changes only the saved setting. The status line
        # says why Denoise does not run for this video, or, while Noise reduction is off, what turning it on
        # runs (the level, with Temporal when on). The level stays ticked while off: turning it on brings it back.
        for name in DENOISERS:
            choice(name, state['denoiser'] == name, {'denoise': True, 'denoiser': name})
        temporal = bool(state['denoiseTemporal'])
        switch('Temporal', '', temporal, {'denoiseTemporal': not temporal}, None, DENOISE_TEMPORAL_TIP)
        section(state['denoiseStatus'] if state['denoise']
                else kept_line(state['denoiser'] + (' · temporal' if temporal else '')))
    elif page == 'artifacts':
        for name in RESTORER_NAMES:
            choice(name, state['restorer'] == name, {'artifacts': True, 'restorer': name},
                   auto_pick(name, values['artifacts']))
        section(state['artifactStatus'] if state['artifacts'] else kept_line(state['restorer']))
    elif page == 'deband':
        for name in DEBANDER_NAMES:
            choice(name, state['debander'] == name, {'deband': True, 'debander': name},
                   auto_pick(name, values['deband']))
        if state['debander'] == 'mpv built-in':
            section('mpv strength')
            for name in DEBAND_STRENGTHS:
                choice(name, state['debandStrength'] == name, {'deband': True, 'debandStrength': name})
        section(state['debandStatus'] if state['deband'] else kept_line(state['debander']))
    elif page == 'motion':
        # Auto (the player's default: design 11.17, Default), then the modes (Off is the switch on the
        # Post-processing row; picking a mode turns it on). Auto chosen, it alone is ticked, its value what runs (the
        # row's after 'Auto · ': auto_pick); off, the mode kept for the switch stays ticked. A mode that cannot help
        # for this video is greyed with its reason (motion_menu's why); Partial and Smooth have their pictures per
        # second as a slider (step_slider) under the modes.
        motion_menu = state['motionMenu']
        motion_on = state['motionOn']
        auto = state['motionAuto']
        choice(MOTION_AUTO, auto, {'motion': MOTION_AUTO}, auto_pick(MOTION_AUTO, values['motion']),
               tip=motion_menu['autoTip'])
        ticked = None if auto else state['motion'] if motion_on else state['motionMode']
        for name in MOTION_MODES:
            choice(name, ticked == name, {'motion': name}, MOTION_HINTS.get(name, ''),
                   reason=motion_menu['why'].get(name))
        if MOTION_LEVELS.get(ticked) in ('partial', 'smooth'):
            rows.append({'kind': 'slider', 'title': 'Pictures per second', 'value': motion_menu['rateValue'],
                         'tip': MOTION_RATE_TIP,
                         'steps': [{'label': step['label'], 'title': step['title'], 'checked': step['checked'],
                                    'enabled': step['enabled'], 'tip': step['tip'],
                                    'change': {'motionRate': step['rate']}}
                                   for step in reversed(motion_menu['steps'])]})
            section(motion_menu['rateLine'])
        # Off, Motion's forms for faster frames may still run at Match's mode (Even motion at faster speeds,
        # the Local Player): its status then says what runs, not the kept line. A kept mode greyed for this video
        # is said there: the switch turns it on all the same (the user's mode), and it does nothing for this video.
        # The kept line does not repeat Partial's and Smooth's step: the slider above ticks it. (A status of ''
        # is only the instant before a window's first apply_picture, made as it is built.) Following Auto the switch
        # is on: the status line says what runs, if anything; Auto's answer and why follow (off means off), and the
        # line on the display's rate where it has one.
        kept = state['motionMode'] if ticked is None else ticked
        kept += ', not needed for this video' if motion_menu['why'].get(kept) else ''
        if motion_on and not auto or state['motionStatus'] not in ('', 'Off'):
            section(state['motionStatus'])
        elif not auto:
            section(kept_line(kept))
        section(motion_menu['auto'])
        section(motion_menu['display'])
        section(motion_menu['tip'])
    elif page == 'sharpen':
        for name in SHARPENERS:
            choice(name, state['sharpener'] == name, {'sharpen': True, 'sharpener': name},
                   auto_pick(name, values['sharpen']))
        section(state['sharpenStatus'] if state['sharpen'] else kept_line(state['sharpener']))
    elif page == 'levels':
        rows += [level_row(key, state[key], state['levelsOff']) for key in LEVELS]
    elif page == 'dither':
        for name in DITHERS:
            choice(name, state['dither'] == name, {'dither': name}, auto_pick(name, values['dither']), stay=True)
        section(state['ditherStatus'])
    elif page == 'gpufit':
        for name in GPU_FIT:
            choice(name, state['gpuFit'] == name, {'gpuFit': name}, GPU_FIT_HINTS.get(name, ''), stay=True)
        section(state['gpuFitStatus'])     # the choices' tip is on the Post-processing row
    elif page == 'shaders':
        rows += [dict(row) for row in state['shaders']]
    return rows


def picture_page(p, page, state):
    """Post-processing page `page` for the browser's in-page menu: {title, parent, rows}, the title
    of its back row, the page Back returns to ('main' for Post-processing) and picture_rows."""
    return {'title': PAGE_TITLES[page], 'parent': PARENT_PAGES.get(page, 'main'), 'rows': picture_rows(p, page, state)}


# The pages the browser's in-page menu gets from the player, each when it shows it (menu_page): the
# Post-processing pages, the Subtitles page's (Second subtitles, Size and position, Text style, Subtitle delay,
# Subtitle mode), the HDR output pages, the presets pages, the Audio pages, Playback speed, Picture size and
# Screenshots.
MENU_PAGES = (*PICTURE_PAGES, *PIPELINE_PAGES, 'sub_second', subtitle_size.PAGE, subtitle_text.PAGE, 'sub_delay',
              'sub_mode', *DISPLAY_PAGES, *preset_menu.PAGES, *youtube_audio.PAGES, 'speed', *SIZE_PAGES, PAGE_SHOTS)
# Pages no extension that takes the whole menu at once ('menu', BrowserBridge._older_menu) has a row for: left out
# of it (the Second subtitles page of a video in many languages alone would not fit its message).
LATER_PAGES = ('sub_second', subtitle_text.PAGE, 'sub_mode')


def menu_page(p, page, state=None):
    """Page `page` of MENU_PAGES as the browser's in-page menu renders it: picture_page (`state`:
    p.picture_state(), given where several pages are made), Size and position (subtitle_size.page), Subtitle
    delay and the other pages of the Subtitles page (subtitle_page), whose 'value' is each one's row there, an HDR
    output page (display_menu.display_page), a presets page (preset_menu.page_model), an Audio page
    (youtube_audio.page), Playback speed (local_speed.page) or Picture size and Aspect ratio
    (local_view.PictureSize.view_page). A page id is the gear menu's;
    'subtitles' is the extension's own Subtitles/CC page. A row's fields that hold nothing (an empty
    tip or value, no page, not checked, not staying) are left out: the extension reads a missing one
    as that."""
    if page in preset_menu.PAGES:
        model = preset_menu.page_model(p.presets, page)
    elif page == 'sub_delay':
        model = {'title': PAGE_TITLES[page], 'parent': 'subtitles', 'value': delay_text(p.subtitle_delay()),
                 'rows': subtitle_delay_rows(p)}
    elif page == subtitle_size.PAGE:
        model = subtitle_size.page(p.subtitle_style, p.lowest_position())
    elif page in ('sub_second', subtitle_text.PAGE, 'sub_mode'):
        model = subtitle_page(p, page)
    elif page in DISPLAY_PAGES:
        model = display_menu.display_page(p, page)
    elif page in youtube_audio.PAGES:
        model = youtube_audio.page(p, page)
    elif page == 'speed':
        model = local_speed.page(p.speed.value())
    elif page in SIZE_PAGES:
        model = view_of(p).view_page(page)
    elif page == PAGE_SHOTS:
        model = view_of(p).shots_page()
    else:
        model = picture_page(p, page, p.picture_state() if state is None else state)
        if page == 'motion' and p.browser_refresh is not None and p._match_feature() is None:
            from .local_refresh import MATCH_TITLE, PAGE_RATE
            model['rows'] += [{'kind': 'section', 'text': 'Refresh rate'},
                              {'kind': 'toggle', 'title': MATCH_TITLE, **PAGE_RATE.row()},
                              p.browser_refresh.sync_row()]
    return compact_page(model)


def menu_pages(p, pages=MENU_PAGES):
    """Pages of the in-page menu (menu_page), made with one picture state."""
    state = p.picture_state()
    return {page: menu_page(p, page, state) for page in pages}


def menu_rows(p):
    """The rows that open a page of MENU_PAGES from the in-page menu's own pages, which the status
    carries (key 'menuRows'): Audio, Picture size and Screenshots while a video plays and HDR output on the main
    page, and on the Subtitles page Second subtitles (while a video is open), Size and position, Text style, Subtitle
    delay and Subtitle mode, {page: {title, value}}; with them the Subtitles page's slider Brightness in HDR
    ('sub_hdr', a row of kind 'slider' whose steps' changes go with the 'display' action)."""
    view = view_of(p)
    size = view.size_row()
    shots = [(SHOT_PAGES['screenshots'], view.screenshot_value(), None, PAGE_SHOTS)] if size else []
    rows = {page: {'title': title, 'value': value}
            for title, value, _glyph, page in (youtube_audio.main_row(p), *([size] if size else []), *shots,
                                                display_menu.main_row(p))}
    if p.loaded:
        rows['sub_second'] = {'title': PAGE_TITLES['sub_second'], 'value': second_subtitles_value(p)}
    return {**rows, subtitle_size.PAGE: {'title': subtitle_size.TITLE, 'value': subtitle_size.value(p.subtitle_style)},
            subtitle_text.PAGE: {'title': subtitle_text.TITLE, 'value': subtitle_text.value(p.subtitle_text)},
            'sub_delay': {'title': PAGE_TITLES['sub_delay'], 'value': delay_text(p.subtitle_delay())},
            'sub_mode': {'title': PAGE_TITLES['sub_mode'], 'value': subtitle_mode_value(p)},
            'sub_hdr': display_menu.sub_white_slider(p)}


EMPTY_FIELDS = {'tip': '', 'value': '', 'page': None, 'checked': False, 'stay': False}


def _empty(key, value):
    return key in EMPTY_FIELDS and type(value) is type(EMPTY_FIELDS[key]) and value == EMPTY_FIELDS[key]


def compact_page(model):
    """A menu page with its rows' empty fields left out (menu_page)."""
    rows = [{k: v for k, v in row.items() if not _empty(k, v)} for row in model.get('rows', ())]
    return {**model, 'rows': rows}


# KEY_TABLE's key names that the browser names otherwise (KeyboardEvent.key).
BROWSER_KEYS = {'Left': 'ArrowLeft', 'Right': 'ArrowRight', 'Up': 'ArrowUp', 'Down': 'ArrowDown', 'Space': ' ',
                'PgUp': 'PageUp', 'PgDown': 'PageDown', 'Esc': 'Escape'}


def key_bindings(actions, skip=()):
    """The page's keys (status key 'keys'): {key: action} of KEY_TABLE's default keys for
    `actions` except `skip`, in the browser's names: KeyboardEvent.key with letters
    lower-case, after the modifiers 'Ctrl+', 'Alt+', 'Shift+' (Shift only before a letter or
    a named key: a shifted character is its own key). The same table the YouTube window
    binds, so the in-page keys follow it."""
    keys = {}
    for action in actions:
        for text in KEY_TABLE[action][2]:
            if text in skip:
                continue
            mods, name = (text[:-2], '+') if text.endswith('++') else (
                text.rpartition('+')[0], text.rpartition('+')[2] or text)
            name = BROWSER_KEYS.get(name, name.lower() if len(name) == 1 else name)
            keys[f'{mods}+{name}' if mods else name] = action
    return keys


class UpNextCard(QWidget):
    """Up next on the picture (player_next.NextMixin._count_up_next): a tool window of the player at the
    picture's bottom left, above the console's place (the settings sheet opens on the right),
    never activated and never focused (the console's rule: the keys stay the player window's). It
    names what plays next, counts down, and has Play now and Cancel, which name their keys (N and
    Esc by default). Shown while the countdown runs and the video page shows, and only while the player
    is the active window, as the console: a window of the player shown over another app's window
    lifts the player above it. Hidden with the window, while it is minimized and on the local player's home
    page.
    In a window narrower than the card and the settings sheet together the sheet, a popup, lies over it."""
    WIDTH = 300         # logical px at scale 1
    MARGIN = 16         # from the picture's left edge and from the console's place
    FOLLOW_MS = 100     # placed again this often while counting (the window may move)

    def __init__(self, player, play_now, cancel):
        super().__init__(player, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.player = player
        self.k = None
        self.counting = False
        self.name = ''
        self.setObjectName('upNextCard')
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setAccessibleName('Up next')
        outer = QVBoxLayout(self)
        self.caption = self._label('caption')
        self.caption.setFont(time_font())
        self.title = self._label('title')
        outer.addWidget(self.caption)
        outer.addWidget(self.title)
        row = QHBoxLayout()
        outer.addLayout(row)
        self.now_button = self._button('primary', play_now, row)
        row.addStretch(1)
        self.cancel_button = self._button('plain', cancel, row)
        self.timer = QTimer(self)
        self.timer.setInterval(self.FOLLOW_MS)
        self.timer.timeout.connect(self.follow)

    def _label(self, name):
        label = QLabel()
        label.setObjectName(name)
        label.setWordWrap(True)
        label.setTextFormat(Qt.TextFormat.PlainText)
        return label

    def _button(self, name, callback, row):
        button = QPushButton()
        button.setObjectName(name)
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)     # the keys stay the player window's
        button.clicked.connect(lambda _=False: callback())
        row.addWidget(button)
        return button

    def show_for(self, name, seconds, now_key='', cancel_key=''):
        """Count down to ``name``: the card shows (where it can) until withdraw()."""
        from .local_tour import wrap_long_words
        self.name = name
        self.title.setText(wrap_long_words(name))       # a long name without spaces wraps too
        self.set_keys(now_key, cancel_key)
        self.counting = True
        self.count(seconds)
        self.timer.start()
        self.follow()

    def set_keys(self, now_key, cancel_key):
        """The buttons name the keys in effect (the shortcuts editor may change them while it counts)."""
        for button, text, key in ((self.now_button, 'Play now', now_key), (self.cancel_button, 'Cancel', cancel_key)):
            button.setText(f'{text} ({key})' if key else text)
            button.setAccessibleName(button.text())
        if self.isVisible():
            self.place()

    def count(self, seconds):
        self.caption.setText(f'Up next in {seconds} s')
        self.setAccessibleDescription(f'{self.name}, in {seconds} s')

    def withdraw(self):
        self.counting = False
        self.timer.stop()
        self.hide()

    def follow(self):
        """In place while it counts and the picture shows; hidden otherwise."""
        p = self.player
        active = QApplication.activeWindow() in (p, p.controls, p.settings_menu)
        shown = (self.counting and active and p.isVisible() and not p.isMinimized() and not p.home_visible()
                 and not getattr(p, 'video_covered', False))
        if shown:
            self.place()
            if not self.isVisible():
                self.show()
        elif self.isVisible():
            self.hide()

    def place(self):
        p = self.player
        self.restyle(ui_scale(p))
        px = lambda value: max(1, round(value * self.k))     # noqa: E731
        video = p.video
        width = min(px(self.WIDTH), max(1, video.width() - 2 * px(self.MARGIN)))
        layout = self.layout()
        for _ in range(2):      # again once laid out at the new size and fonts (measured right only then)
            layout.invalidate()
            height = layout.totalHeightForWidth(width)
            if self.size() == QSize(width, height):
                break
            self.setFixedSize(width, height)
            layout.activate()
        point = video.mapToGlobal(QPoint(px(self.MARGIN),
                                         video.height() - px(Controls.HEIGHT) - px(self.MARGIN) - height))
        if point != self.pos():
            self.move(point)

    def restyle(self, k):
        if k == self.k:
            return
        self.k = k
        px = lambda value: max(1, round(value * k))     # noqa: E731
        self.layout().setContentsMargins(px(16), px(12), px(16), px(12))
        self.layout().setSpacing(px(6))
        self.setStyleSheet(
            f'QWidget#upNextCard {{ background: {T.SURFACE_RAISED}; border: 1px solid {T.SEPARATOR}; '
            f'border-radius: {px(8)}px; }} '
            f'QLabel {{ color: {T.TEXT_PRIMARY}; font-size: {px(T.TYPE_BODY[0])}px; background: transparent; }} '
            f'QLabel#caption {{ color: {T.TEXT_SECONDARY}; font-size: {px(T.TYPE_CAPTION[0])}px; }} '
            f'QLabel#title {{ font-weight: {T.TYPE_BODY_STRONG[1]}; }} '
            f'QPushButton {{ color: {T.TEXT_PRIMARY}; background: transparent; border: 1px solid {T.BORDER_CONTROL}; '
            f'border-radius: {px(8)}px; padding: {px(6)}px {px(10)}px; font-size: {px(13)}px; }} '
            f'QPushButton:hover {{ background: {T.rgba(T.TINT, T.TINT_HOVER)}; }} '
            f'QPushButton#primary {{ color: {T.TEXT_ON_ACCENT}; background: {T.ACCENT}; border: none; '
            f'font-weight: {T.TYPE_BODY_STRONG[1]}; }} '
            f'QPushButton#primary:hover {{ background: {T.ACCENT_HOVER}; }} '
            f'QPushButton#primary:pressed {{ background: {T.ACCENT_PRESSED}; }}')


class SettingsMenu(QWidget):
    TITLES = {**PAGE_TITLES, **DISPLAY_TITLES, **preset_menu.TITLES}  # page -> back-row title
    # sub-page -> page that Back/Escape returns to (else main)
    PARENTS = {**PARENT_PAGES, **DISPLAY_PARENTS, **preset_menu.PARENTS}
    WIDTH = 430        # both desktop players' sheets (local_ui.LocalSettingsMenu too)
    VALUE_WIDTH = 130  # the main page's Post-processing summary is shortened to this (fits_value)
    TITLE_KEEP = 128   # a row's title keeps this much before its value (96 cut "Artifact removal" at 1.2)
    ALIGN_VALUES = False  # rows without a chevron keep their value in the chevron rows' column
    CLOSING_PRESS = 0.25  # s: a press on the gear this soon after the menu closed is the one that closed it
    # The player has an Advanced window (the YouTube player); the Local Player
    # has none (design 11.1): no row here, and install() builds no dialog.
    ADVANCED = True
    FOLD_CUE = True    # the cue that a page goes on below the sheet's edge (FoldCue; both desktop players)
    k = 1.0    # the scale its rows are drawn at (ui_scale; set_scale)

    def __init__(self, player):
        super().__init__(player, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.player = player
        if player.browser_refresh is not None:
            # the YouTube window's own pages: Video with Chapters, Picture size and Screenshots (local_view) and
            # Browser sign-in (local_ytdlp), and Playlist while a page's playlist plays (fill_queue)
            from .local_view import WindowViewFeature as view
            from .local_ytdlp import WindowSigninFeature as signin
            self.TITLES = {**self.TITLES, 'video': 'Video', 'chapters': 'Chapters', 'queue': 'Playlist',
                           'repeat': 'Repeat', **player.browser_refresh.PAGES, **view.PAGES, **signin.PAGES}
            self.PARENTS = {**self.PARENTS, 'chapters': 'video', 'repeat': 'queue', **player.browser_refresh.PARENTS,
                            **view.PARENTS, **signin.PARENTS}
        # A click on the gear while the menu is open closes the popup; replaying
        # that press would reach the gear and open the menu again. This does not
        # cover the gear itself: it is in another window (Controls), and Qt
        # delivers the press there anyway. eventFilter() handles the gear.
        self.setAttribute(Qt.WidgetAttribute.WA_NoMouseReplay)
        self._watched = []       # the player's menu buttons (menu_toggles), once watched
        self._hidden_at = None   # monotonic time the menu last closed
        self.setObjectName('settingsMenu')
        self.k = 1.0       # the scale its rows are drawn at (ui_scale: larger in full screen)
        self.setFixedWidth(self.WIDTH)
        outer = QVBoxLayout(self)
        self._restyle()
        self.scroll = MenuScroll()
        # No frame: its 2 px border made every page 4 px taller than the popup (a scroll bar
        # for 4 px), and the viewport narrower than the width pages are laid out for.
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # rows take focus, not the frame
        outer.addWidget(self.scroll, 1)
        # Rows pinned under the scrolling rows (Compare original on Post-processing): right under
        # the last row while the page fits, at the sheet's bottom edge once it scrolls (fit).
        self.footer = None
        self.footer_rows = None
        outer.addStretch(0)
        self.body = None
        self.status_note = None       # the open page's live status line (fill_display)
        self.page = 'main'
        self._picture_shown = None    # picture_view() of the page as rendered
        self._picture_pending = False
        self._scroll_goal = None      # scroll position to restore once the re-rendered page is laid out
        self.scroll.verticalScrollBar().rangeChanged.connect(self._range_changed)
        self.fold_cue = self.scroll.fold_cue = FoldCue(self.scroll) if self.FOLD_CUE else None

    def px(self, value):
        """``value`` logical px at scale 1, at the sheet's scale."""
        return max(1, round(value * self.k))

    def _restyle(self):
        # A sheet flush with the picture's right edge: square, a hairline on its inner edge.
        px = self.px
        scaled = '' if self.k == 1 else (f'QWidget#settingsMenu QWidget {{ font-size: {px(T.TYPE_BODY[0])}px; }} '
                                         f'QScrollBar:vertical {{ width: {px(6)}px; }} '
                                         f'QScrollBar::handle:vertical {{ border-radius: {px(3)}px; '
                                         f'min-height: {px(24)}px; }} ')
        self.setStyleSheet(f'QWidget#settingsMenu {{ background: {T.SURFACE_RAISED}; '
                           f'border-left: 1px solid {T.SEPARATOR}; }} ' + scaled +
                           'QWidget#menuBody, QWidget#menuFooter { background: transparent; } '
                           'QPushButton { border-radius: 0; text-align: left; } '
                           f'QLabel:disabled {{ color: {T.TEXT_DISABLED}; }} '
                           'QWidget#qt_scrollarea_vcontainer { background: transparent; }')
        self.layout().setContentsMargins(px(8), px(8), px(8), px(8))

    def set_scale(self, k):
        """Draw the sheet at ``k`` (ui_scale) and lay the open page out again at it."""
        if k == self.k:
            return False
        self.k = k
        self._restyle()
        if self.fold_cue is not None:
            self.fold_cue.set_scale(k)
        if self.body is not None:
            self.main() if self.page == 'main' else self.options(self.page)
        return True

    def end_drags(self):
        """The open page's slider drags end without a pick: the menu closes or draws its page again."""
        for control in self.page_widgets(StepSlider):
            control.cancel()

    speed_control = None    # Playback speed's inline control (local_speed.SpeedControl) while its page shows

    def editing(self):
        """Whether a value is being typed in the open page, or a slider's handle or a speed button is held (the
        page is not drawn again meanwhile)."""
        control = self.speed_control
        if control is not None and control.editing():
            return True
        return any(slider.track is not None and slider.track.isSliderDown() for slider in self.page_widgets(StepSlider))

    def reset(self):
        self.speed_control = None
        self.end_drags()
        self.status_note = None     # the open page's live status line (fill_display)
        self._picture_shown = self.picture_view(self.page)
        self._scroll_goal = None
        old = self.scroll.takeWidget()
        if old:
            old.deleteLater()
        if self.footer is not None:
            self.layout().removeWidget(self.footer)
            self.footer.hide()
            self.footer.deleteLater()
        self.footer = QWidget()
        self.footer.setObjectName('menuFooter')
        self.footer_rows = QVBoxLayout(self.footer)
        self.footer_rows.setContentsMargins(0, 0, 0, 0)
        self.footer_rows.setSpacing(0)
        self.footer.hide()          # shown once a row is pinned (toggle_row's `pinned`)
        self.layout().insertWidget(1, self.footer)
        self.body = QWidget()
        self.body.setObjectName('menuBody')
        self.rows = QVBoxLayout(self.body)
        self.rows.setContentsMargins(0, 0, 0, 0)
        self.rows.setSpacing(0)
        # The rows are kept at the top by a stretch after them (add_to_page), not by the layout's
        # alignment: an aligned layout is laid out in its size hint's height, which counts a wrapped
        # note at its hint's width, not the page's, and cut the note's last line.
        self.rows.addStretch(1)
        self._stretched = self.rows         # the layout, not its item: a kept item wrapper outlives its item
        self.scroll.setWidget(self.body)

    def row_height(self):
        """The open page's row height: Post-processing's lower (POST_ROW), every other page's ROW."""
        return POST_ROW if self.page == 'post' else ROW

    def add_to_page(self, widget):
        """Put ``widget`` on the open page after its last row (before the stretch that keeps them at the top)."""
        # A layout without that stretch (a test's stand-in page) takes the widget at its end.
        stretched = getattr(self, '_stretched', None) is self.rows
        self.rows.insertWidget(self.rows.count() - 1 if stretched else -1, widget)

    def row(self, title, value='', glyph=None, callback=None, checked=False, arrow=False, add=True, align=None,
            opens=None, reason=None):
        """A row; ``opens``: an OPENS key when its click does more than the menu (a dialog, Explorer, the
        browser, a download, the network). ``reason``: why it cannot be taken now (picture_status.Reason):
        greyed, its short form the value and the whole its tooltip (design 10 R6)."""
        value = reason.short if reason else value
        px = self.px
        button = MenuRow()
        button.setProperty('opens', OPENS[opens] if opens else '')
        button.setFixedHeight(px(self.row_height()))
        button.setAccessibleName(f'{title} {value}'.strip())
        button.setProperty('title', title)   # refresh_picture() refocuses the row by it
        # Mouse clicks must not leave a focus highlight that looks like hover;
        # keyboard navigation focuses rows explicitly.
        button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        button.setProperty('submenu', arrow)
        button.setProperty('marked', bool(checked))    # the check mark (a radio row's state)
        glyph = self.row_glyph(glyph)
        button.setProperty('glyph', glyph or '')        # the icon column's glyph (row_glyph's rule)
        layout = QHBoxLayout(button)
        layout.setContentsMargins(px(14), 0, px(12), 0)
        layout.setSpacing(px(16))
        mark = QLabel()
        mark.setFixedSize(px(24), px(24))
        if glyph or checked:
            mark.setPixmap(icon(glyph or 'check').pixmap(px(24), px(24)))
        layout.addWidget(mark)
        # The title and the value share the row (TitleValue): neither is cut while two lines each
        # hold them; only beyond that one ends in … (its row's hover shows it whole:
        # MenuRow.hover_text), the title keeping TITLE_KEEP first, so the menus' own titles
        # (Artifact removal, Noise reduction) stay whole at every scale.
        texts = TitleValue(title, value, px(self.TITLE_KEEP), layout.spacing())
        if texts.value is not None:
            texts.value.setFont(time_font(px(13)))
            texts.value.setStyleSheet(f'color: {T.TEXT_SECONDARY}; font-size: {px(13)}px;')
        layout.addWidget(texts, 1)
        if arrow:
            chevron = QLabel()
            chevron.setPixmap(icon('chevron-right').pixmap(px(18), px(18)))
            layout.addWidget(chevron)
        elif value and (self.ALIGN_VALUES if align is None else align):
            layout.addSpacing(px(18) + layout.spacing())  # spacer items get no layout spacing
        if callback:
            button.clicked.connect(callback)
        if reason:
            button.setEnabled(False)
            button.setToolTip(reason)
        if add:
            self.add_to_page(button)
            # A visible menu shows added rows only on the next event pass; focus_row()
            # right after a page change must be able to focus them now.
            button.show()
        return button

    def row_glyph(self, glyph):
        """The glyph a row of the open page shows: ``glyph`` as given here; the local player's
        menus apply one icon rule per page (LocalSettingsMenu.row_glyph)."""
        return glyph

    def toggle_row(self, title, value, checked, callback, advanced=None, pinned=False, glyph=None,
                   opens=None, advanced_opens=None, reason=None):
        """A switch row; the chevron beside it (or Right) opens advanced options. ``pinned``: in
        the footer under the scrolling rows, so it stays in view (Compare original). ``glyph``: its
        icon, on a page whose rows all have one (local_ui.icon_rule). ``opens``/``advanced_opens``: an
        OPENS key when the switch's click, or the chevron's, does more than the menu (row). ``reason``: why
        it cannot be changed now (picture_status.Reason): greyed, saying it (design 10 R6). The value follows
        picture_status.switch_value (design 10 R2)."""
        value = switch_value(checked, reason.short if reason else value)
        line = QWidget()
        # A plain QWidget otherwise takes the application's dark window background.
        line.setStyleSheet('background: transparent;')
        px, height = self.px, self.row_height()
        line.setFixedHeight(px(height))
        layout = QHBoxLayout(line)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        button = self.row(title, value, glyph, callback=callback, add=False, align=False, opens=opens, reason=reason)
        button.setCheckable(True)
        button.setChecked(checked)
        # spoken, the switch's word once: a value leading with it ("On · Double") is said "Rescale on Double"
        word = 'on' if checked else 'off'
        said = str(value).strip()
        if said.lower().startswith(word + ' · '):
            said = said[len(word) + 3:]
        button.setAccessibleName(f"{title} {word} {said}".strip())
        button.layout().addWidget(Switch(checked, button, self.k))
        layout.addWidget(button, 1)
        if advanced:
            more = SheetButton()
            more.setFixedSize(px(height), px(height))
            more.setIcon(icon('chevron-right'))
            if self.k != 1:
                more.setIconSize(QSize(px(16), px(16)))
            more.setAccessibleName(f'{title} options')
            more.setToolTip(f'{title} options')
            more.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            more.clicked.connect(advanced)
            more.setProperty('opens', OPENS[advanced_opens] if advanced_opens else '')
            layout.addWidget(more)
            button.setProperty('advanced', more)
        else:
            layout.addSpacing(px(height))
        if pinned:
            self.footer_rows.addWidget(line)
            self.footer.show()
        else:
            self.add_to_page(line)
        line.show()
        return button

    def section(self, text):
        """A heading or status line. It wraps: a long status (a fallback's reason) must not
        widen the page past the menu, which cannot scroll sideways."""
        heading = QLabel(text)
        heading.setFont(time_font(self.px(T.TYPE_CAPTION[0])))
        heading.setTextFormat(Qt.TextFormat.PlainText)
        heading.setWordWrap(True)
        # Margins (not style-sheet padding) so heightForWidth sizes the wrapped text exactly.
        px = self.px
        heading.setContentsMargins(px(54), px(8), px(14), px(2))
        heading.setStyleSheet(f'color: {T.TEXT_SECONDARY}; font-size: {px(T.TYPE_CAPTION[0])}px;')
        self.add_to_page(heading)
        heading.show()
        return heading

    NOTE_COLORS = {None: T.TEXT_SECONDARY, 'muted': T.TEXT_SECONDARY, 'warning': T.WARNING, 'info': T.INFO}

    def note(self, text, kind=None):
        """Wrapped explanatory text inside a page (section() is one line). kind 'muted' is
        a quieter aside. 'warning' (a real caution) and 'info' (purely informational) are
        never colour alone: violet / blue, the alert / information icon in the icon column and
        the word "Warning: " / "Note: "."""
        px = self.px
        margins = (px(54), px(4), px(14), px(8))
        if kind in ('warning', 'info'):
            label = MessageLabel(kind, text, icon_x=px(26), icon_size=px(16), margins=margins)
        else:
            label = QLabel(text)
            label.setWordWrap(True)
            label.setTextFormat(Qt.TextFormat.PlainText)
            # Margins (not style-sheet padding) so heightForWidth sizes the wrapped text exactly.
            label.setContentsMargins(*margins)
        label.setFont(time_font(px(13)))
        label.setStyleSheet(f'color: {self.NOTE_COLORS[kind]}; font-size: {px(13)}px;')
        self.add_to_page(label)
        label.show()
        return label

    def step_slider(self, item, pick):
        """A row of kind 'slider' (step_slider: title, value, steps, tip, glyph, repick) on the open page;
        ``pick(step)`` runs on a pick."""
        glyph = self.row_glyph(item.get('glyph'))
        control = StepSlider(item['title'], item['value'], item['steps'], self.k, item.get('tip', ''),
                             glyph=icon(glyph) if glyph else None, repick=bool(item.get('repick')))
        control.shown.setFont(time_font(self.px(T.TYPE_BODY[0])))
        control.picked.connect(pick)
        if item.get('live'):        # each step on the picture while the handle is dragged; the pick saves it
            control.previewed.connect(lambda step: self.player.preview_picture(step['change'] if step else {},
                                                                               control, control.end_drag))
        self.add_to_page(control)
        control.show()
        return control

    def _stay(self, page, callback, focus):
        def run(_=False):
            callback()
            self.options(page, focus)
        return run

    def subtitle_rows(self):
        """The Subtitles page's rows below its tracks (both players: subtitle_page_rows) and its slider."""
        p = self.player
        rows, item = subtitle_page_rows(p)
        for title, glyph, value, page in rows:
            self.row(title, value, glyph, lambda _=False, page=page: self.options(page), arrow=True)
        self.step_slider(item, lambda step: (p.set_display_setup(**step['change']),
                                             self.options('subtitles', item['title'])))

    def fill_sub_delay(self, page='sub_delay'):
        """The Subtitle delay page from its one definition (subtitle_delay_rows)."""
        p = self.player
        for item in subtitle_delay_rows(p):
            if item['kind'] == 'note':
                self.note(item['text'])
            elif item['kind'] == 'section':
                self.section(item['text'])
            else:
                step = item['step']
                self.row(item['title'], callback=self._stay(
                    page, lambda step=step: p.set_subtitle_delay(0 if step is None else p.subtitle_delay() + step),
                    item['title']))

    def page_widgets(self, kind=QWidget):
        """The open page's widgets of ``kind``: the scrolling rows, then the pinned ones."""
        if self.body is None:
            return []
        return [*self.body.findChildren(kind), *(self.footer.findChildren(kind) if self.footer is not None else ())]

    def focus_stops(self):
        """The open page's rows and its inline controls' stops ('menuStop'), refocused by title."""
        return [w for w in self.page_widgets() if isinstance(w, QPushButton) or w.property('menuStop')]

    def footer_height(self):
        """Height of the rows pinned under the scrolling ones (0 when there are none)."""
        if self.footer_rows is None or not self.footer_rows.count():
            return 0
        return self.footer_rows.sizeHint().height()

    def content_height(self, width=None):
        """Height of the current page's scrolling rows at the menu's width, or at a sheet
        ``width`` (wrapped notes included; the pinned rows are footer_height)."""
        for widget in self.body.findChildren(QWidget):
            widget.ensurePolished()  # style-sheet fonts decide wrapped heights
        self.rows.invalidate()
        width = (self.width() if width is None else width) - 2 * self.px(8)
        height = self.rows.heightForWidth(width) if self.rows.hasHeightForWidth() else -1
        return height if height > 0 else self.rows.sizeHint().height()

    MIN_HEIGHT = 160

    def sheet_rect(self, width=None):
        """The menu is a sheet docked to the right edge of the picture (design-code 9): from
        below the status band (status_band, where mpv's messages appear) down to the
        console's top edge, or to the bottom of the home page. Global logical coordinates;
        ``width`` is the sheet's (default: as it is)."""
        width = self.width() if width is None else width
        area = self.player.menu_area()
        top = status_band(area.height())
        controls = getattr(self.player, 'controls', None)
        bottom = (controls.bar_height() if controls is not None else Controls.HEIGHT) if area is self.player.video else 0
        height = max(self.px(self.MIN_HEIGHT), area.height() - top - bottom)
        top = max(0, min(top, area.height() - bottom - height))
        return QRect(area.mapToGlobal(QPoint(area.width() - width, top)), QSize(width, height))

    def sheet_width(self):
        """WIDTH at the sheet's scale; a page that scrolls gets the scroll bar's width on top,
        so its rows keep the width they are laid out for (labels and values are not cut shorter).
        The pinned rows (footer_height) count: they share the sheet's height."""
        width = self.px(self.WIDTH)
        if self.body is not None and (self.content_height(width) + self.footer_height() + 2 * self.px(8)
                                      > self.sheet_rect(width).height()):
            width += self.scroll.verticalScrollBar().sizeHint().width()
        return width

    def fit(self):
        """Place the sheet (sheet_rect at sheet_width), touching only what changed: the
        console calls this every 100 ms while the menu is open. The sheet is a whole number of
        device pixels wide (device_width), so it ends on the picture's right edge: at 2.5, a
        439 px sheet (1097.5 device px) ended one device pixel past it, Qt rounding its left
        edge and its width up apart. The px added go into the right margin: the rows keep the
        width they are laid out for."""
        if self.set_scale(ui_scale(self.player)):
            return               # the page was laid out again, and fitted, at the new scale
        laid_out = self.sheet_width()
        width = device_width(laid_out, self.player.devicePixelRatioF())
        margin = self.px(8)
        margins = QMargins(margin, margin, margin + width - laid_out, margin)
        if self.layout().contentsMargins() != margins:
            self.layout().setContentsMargins(margins)
        if width != self.width():
            self.setFixedWidth(width)
        # Pinned rows follow the last row while the page fits, and stay at the bottom once it scrolls,
        # their switches in the column of the rows above (clear of the scroll bar).
        if self.footer_rows is not None:
            pinned = QMargins(0, 0, laid_out - self.px(self.WIDTH), 0)
            if self.footer_rows.contentsMargins() != pinned:
                self.footer_rows.setContentsMargins(pinned)
        limit = self.content_height(laid_out) if self.footer_height() else QWIDGETSIZE_MAX
        if limit != self.scroll.maximumHeight():
            self.scroll.setMaximumHeight(limit)
        rect = self.sheet_rect(width)
        if rect.height() != self.height():
            self.setFixedHeight(rect.height())
        if rect.topLeft() != self.pos():
            self.move(rect.topLeft())

    def main_rows(self):
        """Main page rows as (name, value, glyph, page)."""
        p = self.player
        quality = p.quality.currentData()
        playing = p.playing_height()
        page = page_playlist_of(p)
        playlist = page.playlist_label() if page is not None else None
        return [youtube_audio.main_row(p),
                ('Subtitles/CC', p.subtitles.currentText(), 'closed-caption-outline', 'subtitles'),
                ('Playback speed', 'Normal' if p.speed.value() == 1 else f'{p.speed.value():g}×', 'play-speed', 'speed'),
                # while a page's playlist plays in the window (page_playlist): the entry's place, as the local player's
                *([('Playlist', playlist, 'playlist-play', 'queue')] if playlist else []),
                ('Quality', p.quality.currentText() if quality else f'Auto · {playing}p' if playing else 'Auto', 'tune', 'quality'),
                ('Video', p.browser_refresh.menu_value(), 'video-outline', 'video'),
                display_menu.main_row(p),
                ('Post-processing', p.picture_summary(), 'auto-fix', 'post')]

    def fits_value(self, text):
        """``text`` fits a row's value column (VALUE_WIDTH, about 26 characters in the local
        player's menu: local-player-design 10, UX-A) without being cut."""
        font = QFont(T.FONT_FAMILY)
        font.setFamilies([T.FONT_FAMILY, T.FONT_FALLBACK])
        font.setPixelSize(self.px(13))
        return QFontMetrics(font).horizontalAdvance(text) <= self.px(self.VALUE_WIDTH)

    def main_row(self, name, value, glyph, page):
        """A main-page row; the Post-processing summary is shortened to fit (compact_summary)."""
        shown = compact_summary(value, self.fits_value) if page == 'post' and value else value
        button = self.row(name, shown, glyph, lambda _=False, page=page: self.options(page), arrow=True)
        if shown != value:
            button.setToolTip(value)
            button.setAccessibleName(f'{name} {value}')     # a screen reader gets the whole
        return button

    def main(self):
        self.page = 'main'
        self.reset()
        for name, value, glyph, page in self.main_rows():
            self.main_row(name, value, glyph, page)
        if self.ADVANCED:
            # The YouTube player's Advanced window: what the gear menus have nowhere (mpv's deband threshold and
            # grain, the stats line). On the main page, so
            # Post-processing (with its Preset row) fits a 1536×864 window.
            p = self.player
            self.row('Advanced…', glyph='tune', callback=lambda: (self.hide(), p.advanced.show()), opens='window')
        self.fit()

    def options(self, page, focus=None):
        self.page = page
        self.reset()
        self.row(self.TITLES[page], glyph='chevron-left', callback=lambda _=False: self.go_back()).setProperty('back', True)
        self.fill(page)
        self.fit()
        if focus:
            # The back row last: a page is titled as the row that opens it, which may be a row on
            # it too (Keep receiver awake).
            button = row_named(sorted(self.focus_stops(), key=lambda b: bool(b.property('back'))), focus)
            if button is not None:
                button.setFocus()

    def open_page(self, page):
        self.options(page)
        self.show()
        self.focus_row(0)

    def go_back(self):
        """Back (its row, Escape, Left): the page's parent, else the main page."""
        back = self.PARENTS.get(self.page)
        self.options(back) if back else self.main()

    def picked(self, page):
        """Where a pick on ``page`` (a track, a quality, a speed) returns to: the main page."""
        self.main()

    def fill(self, page):
        """Rows of `page` below its back row."""
        p = self.player
        def select(callback):
            callback()
            self.picked(page)
        if page in ('subtitles', 'subtitle_more'):
            groups = p.subtitle_menu()
            for track in groups['primary' if page == 'subtitles' else 'more']:
                button = self.row(track['name'], checked=p.subtitles.currentData() == track['id'],
                    callback=lambda _=False, track=track: select(lambda: p.select_subtitle(track['id'], osd=False)))
                button.setEnabled(track['id'] is not None)
            if page == 'subtitles' and groups['more']:
                self.row('More languages', str(len(groups['more'])), callback=lambda: self.options('subtitle_more'), arrow=True)
            if page == 'subtitles':
                self.subtitle_rows()
        elif page == 'sub_delay':
            self.fill_sub_delay()
        elif page == subtitle_size.PAGE:
            self.fill_rows(page, subtitle_size.rows(p.subtitle_style, p.lowest_position()), p.change_subtitle_style)
        elif page == subtitle_text.PAGE:
            self.fill_rows(page, subtitle_text.rows(p.subtitle_text), p.change_subtitle_text)
        elif page == 'sub_second':
            self.fill_rows(page, second_subtitle_rows(p), lambda track: p.set_secondary(track, osd=False))
        elif page == 'sub_mode':
            self.fill_rows(page, subtitle_mode_rows(p), p.set_subtitle_mode)
        elif page == 'video':
            # the local player's Video rows this window has, in their order (local_ui.VIDEO_ORDER): Browser sign-in in
            # the place of Addresses, which holds it there
            view = view_of(p)
            for row in (self.chapters_row(), view.size_row(), *(row for _, row in p.browser_refresh.main_rows()),
                        view.shots_row(), *(row for _, row in signin_of(p).main_rows())):
                if row is not None:
                    self.main_row(*row)
        elif page == 'chapters':
            self.fill_chapters()
        elif page in (*SIZE_PAGES, *SHOT_PAGES):
            view_of(p).fill(self, page)
        elif page == 'refresh':
            p.browser_refresh.fill(self, page)
        elif page == 'quality':
            # Only the source's own resolutions: this is the stream (input), not the output size.
            playing = p.playing_height()
            for i in range(p.quality.count()):
                auto = not p.quality.itemData(i)
                self.row(p.quality.itemText(i), f'{playing}p' if auto and playing else '', checked=i == p.quality.currentIndex(),
                         callback=lambda _=False, i=i: select(lambda: p.quality.setCurrentIndex(i)))
        elif page == 'speed':
            self.speed_row()
        elif page in PICTURE_PAGES:
            self.fill_picture(page)
        elif preset_menu.is_page(page):
            self.fill_presets(page)
        elif page in DISPLAY_PAGES:
            self.fill_display(page)
        elif page in youtube_audio.PAGES:
            self.fill_rows(page, youtube_audio.rows(p, page, fresh=True),
                           lambda change: youtube_audio.change(p, change))
        elif page == 'queue':
            self.fill_queue()
        elif page == 'repeat':
            p.fill_repeat(self)
        elif page == 'ytdlp_signin':
            signin_of(p).fill(self, page)
        if page == 'subtitles':
            self.row('Load subtitles…', glyph='folder-open-outline', callback=lambda: (self.hide(), p.open_subtitle()),
                     opens='dialog')

    def speed_row(self):
        """Playback speed's inline control (both players: the local player's Video block, the YouTube window's
        Playback speed page), on the player's speed box."""
        self.speed_control = local_speed.SpeedControl(self.player.speed, self.k, icon('play-speed'))
        self.add_to_page(self.speed_control)
        self.speed_control.show()

    def chapters_row(self):
        """Video ▸ Chapters as (name, value, glyph, page) while the video has chapters (both players): the chapter
        playing and how many there are ('3/12'), else how many; None without chapters."""
        chapters = self.player.chapter_menu()
        if not chapters:
            return None
        current = next((i for i, c in enumerate(chapters) if c['selected']), None)
        return ('Chapters', f'{current + 1}/{len(chapters)}' if current is not None else str(len(chapters)),
                'bookmark-multiple-outline', 'chapters')

    def fill_chapters(self):
        """The video's chapters with their start, the one playing ticked; a pick plays it and closes the menu."""
        p = self.player
        for chapter in p.chapter_menu():
            self.row(chapter['title'], clock_text(chapter['start']), checked=chapter['selected'],
                     callback=lambda _=False, c=chapter: (p.select_chapter(c['index']), self.hide()))

    def fill_queue(self):
        """The Playlist page: a page's playlist (page_playlist) and the choices of what plays next (player_next),
        in view at the entry playing, or at the row just changed."""
        p = self.player
        page = page_playlist_of(p)
        row = page.fill_playlist(self) if page is not None else None
        p.fill_next_choices(self, lambda focus: self.options('queue', focus))
        body = self.body
        QTimer.singleShot(0, self, lambda: self._reveal_queue(body, row))

    def _reveal_queue(self, body, playing):
        if self.body is not body:
            return      # drawn again or left meanwhile
        focused = self.focusWidget()
        row = focused if focused in self.focus_stops() and not focused.property('back') else playing
        if row is not None:
            self.scroll.reveal(row)

    def fill_rows(self, page, rows, run):
        """Rows of `page` given as data, as the browser's in-page menu renders them: the Audio pages
        (youtube_audio.rows, audio_menu) and the Subtitles page's (subtitle_size.rows, subtitle_text.rows,
        second_subtitle_rows, subtitle_mode_rows). A row's change goes to ``run``; then the page its row names ('next')
        shows, on that row where it is this page, else on the row that opens this one (a track's pick returns to Audio,
        on its Track row); a switch ('toggle') shows as one."""
        for item in rows:
            kind, title = item['kind'], item.get('title')
            if kind == 'status':
                self.status_note = self.note(item['text'])
                continue
            if kind == 'note':
                self.note(item['text'], item.get('tone'))
                continue
            if kind == 'section':
                self.section(item['text'])
                continue
            if kind == 'slider':        # a short list of steps, inline (step_slider): a pick stays on the page
                self.step_slider(item, lambda step, title=title: (run(step['change']), self.options(page, title)))
                continue
            if kind == 'link':
                button = self.row(title, item['value'], item.get('glyph'),
                                  lambda _=False, to=item['page']: self.options(to), arrow=True)
            else:
                change, target = item['change'], item.get('next', page)
                focus = item.get('name', title) if target == page else self.TITLES.get(page)
                pick = ((lambda _=False, change=change, target=target, focus=focus: (run(change),
                                                                                   self.options(target, focus)))
                        if change is not None else None)
                button = (self.toggle_row(title, item['value'], item['checked'], pick, glyph=item.get('glyph'))
                          if kind == 'toggle' else
                          self.row(title, item.get('value', ''), item.get('glyph'), pick, checked=item.get('checked', False)))
                button.setEnabled(item.get('enabled', True))
                if item.get('name'):
                    button.setAccessibleName(item['name'])
            if item.get('tip'):
                button.setToolTip(item['tip'])

    def fill_picture(self, page):
        """A Post-processing page from its one definition (picture_rows)."""
        p = self.player
        def change(changes, stay=None):
            # Switches stay on this page with focus on the same row, like YouTube; a
            # choice returns to Post-processing unless the row says it stays.
            def run(_=False):
                p.set_picture(changes)
                self.options(page if stay else 'post', stay)
            return run
        for item in picture_rows(p, page):
            kind, title = item['kind'], item.get('title')
            if kind == 'section':
                self.section(item['text'])
                continue
            if kind == 'toggle':
                target = item['page']
                if target == 'pipeline':    # the Rescale pipeline: its editor window (design 11.18)
                    more = lambda _=False: (self.hide(), p.show_pipeline_editor())  # noqa: E731
                else:
                    more = (lambda _=False, target=target: self.options(target)) if target else None
                button = self.toggle_row(title, item['value'], item['checked'], change(item['change'], title), more,
                                         advanced_opens='window' if target == 'pipeline' else None)
            elif kind == 'link' and item['page'] == 'shaders':     # Your shaders: their window (design 11.32)
                button = self.row(title, item['value'], callback=lambda _=False: (self.hide(), p.show_shader_editor()),
                                  arrow=True, opens='window')
            elif kind == 'link':
                button = self.row(title, item['value'], callback=lambda _=False, t=item['page']: self.options(t),
                                  arrow=True)
            elif kind == 'choice':
                button = self.row(title, item['value'], checked=item['checked'],
                                  callback=change(item['change'], title if item['stay'] else None))
                button.setEnabled(item.get('enabled', True))
            elif kind == 'slider':      # a short list of steps, inline (step_slider)
                self.step_slider(item, lambda step, title=title: change(step['change'], title)())
                continue
            else:   # compare: a switch, so its on-state shows; pinned, so a page that scrolls keeps it in view
                button = self.toggle_row(title, item['value'], item['checked'],
                                         lambda: (p.compare.click(), self.options(page, 'Compare original')),
                                         pinned=True)
            if item.get('tip'):
                button.setToolTip(item['tip'])

    def fill_presets(self, page):
        """A presets page from its one definition (preset_menu.rows): a row's change is a presets command;
        the page shown after it is the row's `next` (else this one). Rename… and Import… open a dialog."""
        p = self.player

        def run(change, target, title):
            def pick(_=False):
                p.presets.command(change)
                if p.presets.get(p.presets.effect) is not None:
                    self.options(target if target in self.TITLES else 'presets', title)
            return pick

        def command(name):
            def pick(_=False):
                self.hide()
                p.preset_dialog(name)
            return pick

        p.presets.sync()        # the other player's edits, before the page shows
        for item in preset_menu.rows(p.presets, page):
            kind = item['kind']
            if kind == 'note':
                self.note(item['text'])
                continue
            if kind == 'section':
                self.section(item['text'])
                continue
            title = item['title']
            if kind == 'link':
                button = self.row(title, item['value'], callback=lambda _=False, to=item['page']: self.options(to),
                                  arrow=True)
            elif kind == 'toggle':
                more = (lambda _=False, to=item['page']: self.options(to)) if item.get('page') else None
                button = self.toggle_row(title, item['value'], item['checked'],
                                         run(item['change'], item.get('next', page), title), more)
            elif kind == 'command':
                button = self.row(title, item['value'], callback=command(item['command']), opens='dialog')
            else:
                change = item['change']
                button = self.row(title, item['value'], checked=item['checked'],
                                  callback=run(change, item.get('next', page), title) if change is not None else None)
                button.setEnabled(change is not None or item['checked'])
            if item.get('tip'):
                button.setToolTip(item['tip'])

    def fill_display(self, page):
        """An HDR output page from its one definition (display_menu.display_rows): both players
        and the browser render the same rows. The status line is kept as status_note, which
        refresh_status() updates in place."""
        p = self.player

        def run(change, target, title):
            def pick(_=False):
                p.set_display_setup(**change)
                self.options(target, title)
            return pick

        for item in display_rows(p, page):
            kind = item['kind']
            if kind == 'status':
                self.status_note = self.note(item['text'])
                continue
            if kind == 'note':
                self.note(item['text'], item['tone'])
                continue
            if kind == 'section':
                self.section(item['text'])
                continue
            title = item['title']
            if kind == 'slider':        # a short list of steps, inline (step_slider): a pick stays on the page
                self.step_slider(item, lambda step, title=title: run(step['change'], page, title)())
                continue
            if kind == 'link':
                button = self.row(title, item['value'], item['glyph'],
                                  lambda _=False, to=item['page']: self.options(to), arrow=True)
            elif kind == 'toggle':
                button = self.toggle_row(title, item['value'], item['checked'],
                                         run(item['change'], item['next'], title), glyph=item.get('glyph'))
                button.setEnabled(item.get('enabled', True))
            else:
                change = item['change']
                button = self.row(title, item['value'], item['glyph'], checked=item['checked'],
                                  callback=run(change, item['next'], title) if change is not None else None)
                button.setEnabled(item['enabled'])
            if item.get('tip'):
                button.setToolTip(item['tip'])

    def status_text(self):
        """The open page's live status line (an HDR output page's)."""
        return display_menu.status_text(self.player, self.page) or ''

    def refresh_status(self):
        """The output, a track or what Windows reports changed: re-render an open page that
        shows it (refresh_picture compares what the page shows first)."""
        self.refresh_picture()

    # what the HDR output rows say now (display_menu), also for tests
    def curve_value(self):
        return display_menu.tone_curve_value(self.player)

    def peak_value(self, auto=False):
        return display_menu.peak_value(self.player, auto)

    def tone_mapper_value(self):
        return display_menu.tone_mapper_value(self.player)

    def mode_auto_value(self):
        return display_menu.mode_auto_value(self.player)

    def sdr_value(self):
        return display_menu.sdr_value(self.player)

    def input_range_value(self):
        return display_menu.input_range_value(self.player)

    def output_range_value(self):
        return display_menu.output_range_value(self.player)

    def dolby_vision_value(self):
        return display_menu.dolby_vision_value(self.player)

    def output_hdr(self):
        return display_menu.output_hdr(self.player)

    def picture_view(self, page):
        """What `page` shows of what runs (None for a page that shows none of it)."""
        refresh = self.player.browser_refresh
        if refresh is not None:
            view = view_of(self.player)
            if page == 'video':
                return refresh.row_value(), refresh.sync, self.chapters_row(), view.size_row(), view.shots_row()
            if page == 'chapters':
                return repr(self.player.chapter_menu())
            if page in SIZE_PAGES:
                return repr(view.view_rows(page))
            if page == 'refresh':
                return refresh.status_line(), refresh.sync_value(), refresh.policy, refresh.every_frame, refresh.hold
        if page == 'main' and not hasattr(self, 'live_values'):
            return tuple(value for _, value, _, _ in self.main_rows())
        if page == 'queue':
            playlist = page_playlist_of(self.player)
            return playlist.view() if playlist is not None else None
        if page in youtube_audio.PAGES and not hasattr(self, 'live_values'):    # the local player's are its own
            return repr(youtube_audio.rows(self.player, page))
        if page in DISPLAY_PAGES:
            return repr(display_rows(self.player, page))
        if page == 'sub_delay':
            return repr(subtitle_delay_rows(self.player))
        if page == subtitle_size.PAGE:
            return self.player.subtitle_style, self.player.lowest_position()
        if page == 'subtitles':     # its tracks' check and the rows below them (subtitle_page_rows)
            return self.player.subtitles.currentData(), repr(subtitle_page_rows(self.player))
        if page in ('sub_second', subtitle_text.PAGE, 'sub_mode'):
            return repr(subtitle_page(self.player, page)['rows'])
        if preset_menu.is_page(page):
            return repr(preset_menu.rows(self.player.presets, page))
        if page not in PICTURE_PAGES:
            return None
        return repr(picture_rows(self.player, page))

    def refresh_picture(self):
        """What runs changed (a resize, an Auto pick, a fallback): re-render an open
        page that shows it, keeping the focused row and the scroll position.
        Deferred, so a click's own re-render comes first; a page whose own values
        did not change is left alone (no flicker from a bitrate sample)."""
        if self.isVisible() and self._picture_shown is not None and not self._picture_pending:
            self._picture_pending = True
            QTimer.singleShot(0, self, self._refresh_picture)

    def _refresh_picture(self):
        self._picture_pending = False
        if not self.isVisible() or self._picture_shown is None or self.picture_view(self.page) == self._picture_shown:
            return
        if self.editing():
            self._picture_pending = True                          # one wait, however many updates come
            QTimer.singleShot(200, self, self._refresh_picture)   # after the handle is let go, the value typed
            return
        focus = self.focusWidget()
        title = focus.property('title') if focus in self.focus_stops() else None
        scroll = self.scroll.verticalScrollBar().value()
        if self.page == 'main':
            self.main()
        else:
            self.options(self.page)
        for button in self.focus_stops() if title else ():
            if button.property('title') == title and button.isEnabled():
                button.setFocus()
                break
        self.keep_scroll(scroll)

    def keep_scroll(self, value):
        """Scroll back to `value` after a re-render. The new page is laid out
        later, and until then setValue clamps to its empty range, so the value is
        restored again whenever the range grows, until it fits."""
        bar = self.scroll.verticalScrollBar()
        bar.setValue(value)
        self._scroll_goal = value if value > bar.value() else None
        if self._scroll_goal is not None:   # a page that came out shorter: stop waiting for it
            QTimer.singleShot(1000, self, self._drop_scroll_goal)

    def _drop_scroll_goal(self):
        self._scroll_goal = None

    def _range_changed(self, _low, high):
        if self._scroll_goal is not None:
            self.scroll.verticalScrollBar().setValue(self._scroll_goal)
            if high >= self._scroll_goal:
                self._scroll_goal = None

    def toggle(self):
        if self.isVisible():
            self.hide()
        else:
            self.main()
            self.show()
            self.focus_row(0)

    def focus_row(self, step):
        # Unavailable subtitle rows are disabled and cannot take focus: the arrow keys skip them, so
        # navigation never stops on one.
        # Rows, and the inline controls' stops ('menuStop': the local player's speed slider
        # and field); a control's mouse-only buttons ('noStop') are not stops.
        buttons = [b for b in self.page_widgets() if b.isEnabled() and (
            b.property('menuStop') or (isinstance(b, QPushButton) and not b.property('noStop')))]
        if not buttons or not self.isVisible():
            return
        # The popup's own focus child: QApplication.focusWidget() is None
        # whenever Windows has not (yet) activated the popup.
        current = self.focusWidget()
        if current in buttons:
            button = buttons[(buttons.index(current) + step) % len(buttons)]
        else:
            button = buttons[0 if step >= 0 else -1]
        button.setFocus()
        self.scroll.reveal(button)

    _keys = (Qt.Key.Key_Escape, Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down,
             Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space)

    def showEvent(self, event):
        # app.py's application-wide shortcut filter otherwise sees keys first:
        # Left/Right seeked the video instead of navigating this menu. The
        # filter installed last runs first.
        QApplication.instance().installEventFilter(self)
        for button in self.menu_toggles():
            if button not in self._watched:
                button.installEventFilter(self)   # for the press that closed the menu (eventFilter)
                self._watched.append(button)
        super().showEvent(event)

    def hideEvent(self, event):
        QApplication.instance().removeEventFilter(self)
        self._hidden_at = time.monotonic()
        self.end_drags()
        super().hideEvent(event)

    def eventFilter(self, watched, event):
        kind = event.type()
        if (kind == QEvent.Type.KeyPress and event.key() in self._keys
                and isinstance(watched, QWidget) and (watched is self or self.isAncestorOf(watched))
                and not self.keeps_key(watched, event.key())
                and not (isinstance(watched, MenuRow) and watched.row_key(event))):
            self.keyPressEvent(event)
            return True
        if kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
            button = self.toggle_at(event.globalPosition().toPoint()) if self.isVisible() else None
            if button is not None:
                # A press on the gear closes the menu, and nothing else sees it.
                # Left to Qt, the popup closed on the press, then Qt delivered the
                # same press to the gear (another window, so WA_NoMouseReplay does
                # not apply) and its click opened the menu again. This filter sees
                # the press first, whichever window it arrives at: the popup, which
                # holds the mouse capture, or the control bar, if it lost it.
                self.pressed_toggle(button, kind)
                return True
            if (watched in self._watched and not self.isVisible() and self._hidden_at is not None
                    and time.monotonic() - self._hidden_at < self.CLOSING_PRESS and self.closed_by(watched)):
                # A press reaching the gear just after the menu closed is the
                # press that closed it: a double-click's second event, or a press
                # that something closed the popup for before this filter saw it.
                # Its click would reopen the menu.
                return True
        return False

    # The menu keys an inline control keeps while it has focus: the arrows along a slider
    # (Up and Down still move between rows), the cursor and Enter in a text field, and Escape
    # in a field with a value typed (the field discards it; the next Escape goes back).
    SLIDER_KEYS = frozenset({Qt.Key.Key_Left, Qt.Key.Key_Right})
    REPICK_KEYS = frozenset({Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space})   # a step slider that repicks
    FIELD_KEYS = frozenset({Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Return, Qt.Key.Key_Enter,
                            Qt.Key.Key_Space})

    def keeps_key(self, widget, key):
        """Whether focused ``widget`` (inside the menu) handles ``key`` itself."""
        if isinstance(widget, QSlider):
            return key in self.SLIDER_KEYS or (getattr(widget, 'repick', False) and key in self.REPICK_KEYS)
        if isinstance(widget, QLineEdit):
            return key in self.FIELD_KEYS or (key == Qt.Key.Key_Escape and widget.isModified())
        return False

    def menu_toggles(self):
        """The player's buttons that open this menu (Controls sets menu_toggles: the gear)."""
        toggles = getattr(self.player, 'menu_toggles', None)
        if toggles is None:
            toggles = [getattr(self.player, 'gear', None)]
        return [button for button in toggles if isinstance(button, QWidget)]

    def toggle_at(self, point):
        """The shown menu button at global `point` (outside this menu), or None."""
        if self.rect().contains(self.mapFromGlobal(point)):
            return None
        return next((button for button in self.menu_toggles() if button.isVisible()
                     and button.rect().contains(button.mapFromGlobal(point))), None)

    def on_gear(self, point):
        """Whether global `point` is on one of the player's menu buttons (outside this menu)."""
        return self.toggle_at(point) is not None

    def pressed_toggle(self, button, kind):
        """A press (``kind``: a press or a double-click) on menu ``button`` while the menu
        is open: the gear closes it."""
        self.hide()

    def closed_by(self, button):
        """Whether a press on ``button`` just after the menu closed is the press that closed
        it (the gear: always)."""
        return True

    def keyPressEvent(self, event):
        key = event.key()
        focus = self.focusWidget()
        row = focus if isinstance(focus, QPushButton) and self.isAncestorOf(focus) else None
        if key in (Qt.Key.Key_Escape, Qt.Key.Key_Left) and self.page != 'main':
            self.go_back()
            self.focus_row(0)
        elif key == Qt.Key.Key_Right and row and isinstance(row.property('advanced'), QPushButton):
            row.property('advanced').click()
            self.focus_row(0)
        elif key == Qt.Key.Key_Escape:
            self.hide()
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space) or (
                key == Qt.Key.Key_Right and row and row.property('submenu')):
            # QPushButton ignores Enter outside dialogs.
            if row and row.isEnabled() and not event.isAutoRepeat():
                row.click()
                self.focus_row(0)
        elif key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            self.focus_row(1 if key == Qt.Key.Key_Down else -1)
        elif key != Qt.Key.Key_Right:
            super().keyPressEvent(event)


# Keys an open settings menu keeps: its navigation, and Tab between its rows.
# The player's other shortcuts still act while it is open (app.py eventFilter).
MENU_KEYS = frozenset(SettingsMenu._keys) | {Qt.Key.Key_Tab, Qt.Key.Key_Backtab}


def time_font(size=T.TYPE_BODY[0]):
    """Tabular figures for clocks, the menus' readings and other readings that change while shown, so their
    digits hold their width (docs/brand/design-code.md, Numbers)."""
    font = QFont(T.FONT_FAMILY)
    font.setFamilies([T.FONT_FAMILY, T.FONT_FALLBACK])
    font.setPixelSize(size)
    font.setFeature(QFont.Tag('tnum'), 1)
    return font


# mpv scales its OSD with the window height (720 px reference): its default 16 px margin
# (osd-margin-y) and two 28 px lines (picture_status.OSD_FONT_SIZE), plus 16 px for the
# lines' outline and spacing and some air.
STATUS_BAND_720 = 16 + 2 * 28 + 16


def status_band(height):
    """Logical pixels at the top of a picture `height` px tall that the chrome leaves clear:
    mpv draws its messages there (the status lines, Compare and the first lines of the I overlay)."""
    return -(-height * STATUS_BAND_720 // 720)


UI_SCALE_MAX = 3.0    # a 4K screen at 100 % in full screen
QWIDGETSIZE_MAX = (1 << 24) - 1


def device_width(width, ratio):
    """The narrowest width from ``width`` logical px up (at most 7 more) that is a whole number of
    device pixels at device pixel ratio ``ratio``: at 2.5 an even width, at 1.25 or 1.75 a multiple
    of 4. Qt rounds a window's position and size to device pixels apart, so a sheet ending on the
    screen's edge with half a device pixel in its width ended one device pixel past it."""
    for candidate in range(width, width + 8):
        if abs(candidate * ratio - round(candidate * ratio)) < 1e-6:
            return candidate
    return width


def ui_scale(player):
    """How large the console and the settings sheet are drawn (design-code 9). In a window,
    1: its size follows Windows' display scaling, set for the distance the screen is used
    from. In full screen the screen is watched as a whole, often from a couch, so the chrome
    keeps the share of the screen it has at 1080p and 150 % (a 1280x720 logical px screen):
    the screen's logical height / 720 or width / 1280, whichever is less (a portrait or 4:3
    screen is held by its width, so nothing leaves it), from 1 to UI_SCALE_MAX (2 at 4K and
    150 %, 3 at 4K and 100 %; 1.2 at 4K and 250 %)."""
    if not player.isFullScreen():
        return 1.0
    width, height = player.video.width(), player.video.height()
    if width <= 0 or height <= 0:
        return 1.0
    return round(min(UI_SCALE_MAX, max(1.0, min(height / 720, width / 1280))), 2)



class Controls(QWidget):
    """The console: a separate tool window docked along the bottom of the video
    (design-code 9, local-player-design 11.19). Two rows on a solid ink surface, no
    gradient: the seek bar between the elapsed time and the duration, then three
    clusters: the sound on the left; the transport in the middle (play/pause, the
    largest target, between the player's leading controls); the window's tools on the
    right. HEIGHT fits the black bars of a 2.39:1 film in a 16:9 window of 1280 px or
    more, so on a scope film the console covers no picture. Every size is drawn at
    ui_scale() (1 in a window, larger in full screen); the constants are those at 1.

    It never takes activation or keyboard focus (WindowDoesNotAcceptFocus: a
    click on it answers WM_MOUSEACTIVATE with MA_NOACTIVATE and is still
    delivered). Activated by a click, it held the keyboard: Space pressed the
    clicked button (the info button showed the overlay), and once the bar hid
    after 2.5 s idle, Windows left the activation on the hidden bar, where Qt
    has no focus widget, so every shortcut was dropped until the next click on
    the video. The player window stays the active window instead.

    It also hides the pointer over the playing video when it hides itself:
    mpv's own cursor-autohide cannot, because mpv disables its child window
    (WS_DISABLED) when embedded, so the mouse and WM_SETCURSOR go to the Qt
    VideoSurface, not to mpv. While it shows, the player lifts the main subtitles
    clear of it (PlayerWindow.console_covers)."""
    IDLE_HIDE = 2.5   # s without pointer movement: the bar and the pointer hide
    HEIGHT = 88       # logical px at scale 1; within the 92 px bars of 2.39:1 in 1280x720
    SEEK_ROW = 28     # the seek bar's row: its whole height is the hit area
    BUTTON = 48       # every bar button: a 24 px glyph in a 48 px target (>= ICON_TOUCH_TARGET)
    # The right cluster's buttons may be narrower, never under ICON_TOUCH_TARGET: the local
    # player's (PlayerWindow.BAR_RIGHT_BUTTON) are 40 wide, so a 960 px window keeps its six playback blocks.
    PLAY = 52         # play/pause, round
    VOLUME = 96       # the volume slider's width
    MARGIN = 14       # left and right; even, so play/pause sits on the centre line
    SURFACE_ALPHA = T.CONSOLE_ALPHA   # SURFACE_BASE at 90 % (its pairs: design-code 3)

    def __init__(self, p):
        super().__init__(p, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.player = p
        self.pointer_hidden = False
        self.k = None              # the scale drawn at (apply_scale)
        self._clock_template = None
        self._covers = None        # the height last reported to the player
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        outer = QVBoxLayout(self)
        outer.setSpacing(0)
        # Attach sub-layouts before filling them (here and elsewhere): addLayout()
        # of a filled layout makes PySide wrap each of its items. Qt later deletes
        # an item without telling shiboken, and an object allocated at the same
        # address then comes back to Python as that stale QWidgetItem wrapper.
        self.seek_row = QHBoxLayout()
        outer.addLayout(self.seek_row)
        # Give each clock its font before the application stylesheet first polishes it.
        p.time = QLabel('0:00', self)
        p.time.setObjectName('muted')
        p.time.setFont(time_font())
        p.time.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)  # it hugs the seek bar
        p.time.setAccessibleName('Elapsed time')
        self.seek_row.addWidget(p.time)
        p.seek = SeekBar(Qt.Orientation.Horizontal)
        p.seek.setObjectName('seek')   # the orange-to-yellow beam (design-code: seek bar only)
        p.seek.setAccessibleName('Seek')
        p.seek.setRange(0, 10000)
        p.seek.setEnabled(False)
        p.seek.sliderMoved.connect(lambda _value: p._show_clock())   # a drag: the clock follows the handle
        p.seek.sliderReleased.connect(p._seek)                       # one seek, where it is let go
        p.seek.seekRequested.connect(p._seek)
        p.seek.wheeled.connect(lambda y, x: p.wheel_turned(y, x, seek=True))
        self.seek_row.addWidget(p.seek, 1)
        p.total = QLabel('0:00', self)
        p.total.setFont(time_font())
        p.total.setAccessibleName('Duration')
        self.seek_row.addWidget(p.total)
        buttons = QHBoxLayout()
        outer.addLayout(buttons)
        buttons.setSpacing(0)
        self.left = QHBoxLayout()
        buttons.addLayout(self.left, 1)
        self.centre = QHBoxLayout()
        buttons.addLayout(self.centre)
        self.right = QHBoxLayout()
        buttons.addLayout(self.right, 1)
        self.left.setSpacing(0)
        self.right.setSpacing(0)
        # Left: the sound.
        p.mute = icon_button('volume-high', p.key_tip('Mute', 'mute', 'm'), lambda checked: p.backend.set('mute', checked))
        p.mute.setCheckable(True)
        p.mute.toggled.connect(self.label_mute)
        self.left.addWidget(p.mute)
        # Name before reparenting: joining this style-sheeted window polishes
        # the slider at once, and a later name change never re-matches
        # QSlider#volume (it stayed red instead of white).
        p.volume.setObjectName('volume')
        p.volume.setParent(self)
        p.volume.setAccessibleName('Volume')
        p.volume.wheeled.connect(lambda y, x: p.wheel_turned(y, x))
        self.left.addWidget(p.volume)
        self.left.addStretch()
        # Middle: the transport, play/pause between the player's own controls
        # (leading_controls: the first half before it, the rest after it).
        p.play = icon_button('play', p.key_tip('Play', 'pause', 'k'), p.toggle_pause, cls=PlayButton, size=self.PLAY)
        p.play.setEnabled(False)
        leading = list(p.leading_controls())
        half = len(leading) // 2
        for widget in leading[:half]:
            self.centre.addWidget(widget)
        self.centre.addWidget(p.play)
        for widget in leading[half:]:
            self.centre.addWidget(widget)
        # Right: what the window shows and how.
        self.right.addStretch()
        self._trailing = list(p.trailing_controls())
        for widget in self._trailing:
            self.right.addWidget(widget)
        p.cc = icon_button('closed-caption', p.key_tip(p.CAPTIONS_NAME, 'captions', 'c'), p.toggle_captions)
        self.right.addWidget(p.cc)
        # The menu buttons (PlayerWindow.menu_buttons: the gear; the local player's blocks).
        p.menu_toggles = list(p.menu_buttons())
        for widget in p.menu_toggles:
            self.right.addWidget(widget)
        p.theater_button = icon_button('window-maximize', p.key_tip('Theater mode', 'theater', 't'), p.toggle_theater)
        self.right.addWidget(p.theater_button)
        p.fullscreen_button = icon_button('fullscreen', p.key_tip('Full screen', 'fullscreen', 'f'), p.toggle_fullscreen)
        self.right.addWidget(p.fullscreen_button)
        # Given up first when the console is too narrow to keep play/pause centred (the
        # local player's smallest windows): Playback info stays on I and in the right-click menu.
        # Folded before that, in order: [(full, folded)]: the local player's Playback info, its Processed
        # copy button, then its six playback blocks into one (PlayerWindow.folded_controls; the YouTube player
        # has none).
        self.folds = [(list(full), list(folded)) for full, folded in p.folded_controls()]
        staged = {id(w) for full, folded in self.folds for w in (*full, *folded)}
        self.optional = [w for w in (getattr(p, 'info_button', None),)
                         if w is not None and self.right.indexOf(w) >= 0 and id(w) not in staged]
        for _, folded in self.folds:
            for widget in folded:
                widget.hide()
        self._buttons = [w for w in (p.mute, *leading[:half], p.play, *leading[half:], *self._trailing,
                                     p.cc, *p.menu_toggles, p.theater_button, p.fullscreen_button)
                         if isinstance(w, QPushButton)]
        self.apply_scale(1.0)
        self.last_move = time.monotonic()
        self.last_cursor = QCursor.pos()
        self.state = None
        p.subtitles.currentIndexChanged.connect(self.sync)
        # Pointer polling runs only while the standalone player is shown; window
        # moves, resizes and state changes reposition immediately instead of
        # leaving this separate tool window behind for up to a tick.
        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.update_visibility)
        p.installEventFilter(self)
        p.video.installEventFilter(self)
        if p.isVisible():
            self.timer.start()

    # ------------------------------------------------------------------ scale
    def px(self, value):
        """``value`` logical px at scale 1, at this console's scale."""
        return max(1, round(value * self.k))

    def bar_height(self):
        return self.px(self.HEIGHT)

    def apply_scale(self, k):
        """Draw every size at ``k`` (ui_scale): the bar, its buttons and glyphs, the clocks
        and both sliders keep their proportions."""
        if k == self.k:
            return
        self.k = k
        px, p = self.px, self.player
        self.setStyleSheet('QWidget { background: transparent; } QPushButton { padding: 0; } '
                           f'QSlider::groove:horizontal {{ height: {px(3)}px; }} '
                           f'QSlider::handle:horizontal {{ width: {px(12)}px; margin: -{px(5)}px 0; '
                           f'border-radius: {px(6)}px; }}')
        self.layout().setContentsMargins(px(self.MARGIN), px(4), px(self.MARGIN), px(4))
        self.seek_row.setSpacing(px(12))
        self.centre.setSpacing(px(8))
        size = px(T.TYPE_BODY[0])
        p.time.setStyleSheet(f'color: {T.TEXT_PRIMARY}; font-size: {size}px;')
        p.total.setStyleSheet(f'color: {T.TEXT_SECONDARY}; font-size: {size}px;')
        p.seek.set_scale(k)
        p.seek.setFixedHeight(px(self.SEEK_ROW))
        p.volume.setFixedWidth(px(self.VOLUME))
        # The handle (the groove and its margins above and below) whole at every scale: the slider's own
        # height stayed the one it has at 1, and in full screen the larger handle was cut at top and bottom.
        p.volume.setFixedHeight(px(3) + 2 * px(5) + 2)
        for button in self.buttons():
            side = px(self.PLAY if isinstance(button, PlayButton) else self.BUTTON)
            button.setFixedSize(self.button_width(button), side)
            button.setIconSize(QSize(px(BAR_GLYPH), px(BAR_GLYPH)))
            if isinstance(button, PlayButton):
                button.ring = 2 * k
        if self._clock_template is not None:
            template, self._clock_template = self._clock_template, None
            self.fit_clocks(template)
        self.layout().invalidate()
        self.fit_width()

    def buttons(self):
        """The console's buttons, left to right (kept as they are added: walking the layouts'
        items would wrap them, see __init__)."""
        return list(self._buttons)

    def fit_clocks(self, longest):
        """Both clocks as wide as ``longest``, the longest time this file shows (its
        duration's), so the seek bar never moves as the elapsed time grows."""
        template = re.sub(r'[0-9]', '0', longest)
        if template == self._clock_template:
            return
        self._clock_template = template
        p = self.player
        for clock in (p.time, p.total):
            clock.ensurePolished()
            clock.setMinimumWidth(QFontMetrics(clock.font()).horizontalAdvance(template) + 1)

    def right_button(self):
        """The right cluster's button width (logical px at this scale)."""
        return self.px(max(T.ICON_TOUCH_TARGET, getattr(self.player, 'BAR_RIGHT_BUTTON', None) or self.BUTTON))

    def button_width(self, button):
        if isinstance(button, PlayButton):
            return self.px(self.PLAY)
        return self.right_button() if self.right.indexOf(button) >= 0 else self.px(self.BUTTON)

    def stages(self):
        """What gives way in a narrow bar, in order: [(full, folded)]: the folds, then the
        optional buttons (folded into nothing)."""
        return [*self.folds, *([(self.optional, [])] if self.optional else [])]

    def fold_widths(self):
        """The right cluster's width with 0, 1 … len(stages()) stages folded."""
        px, stages = self.px, self.stages()
        staged = {id(w) for full, folded in stages for w in (*full, *folded)}
        side = self.right_button()
        fixed = sum(side for button in self.buttons() if self.right.indexOf(button) >= 0
                    and id(button) not in staged and button.isVisibleTo(self))
        return [fixed + sum(side * len(folded if i < n else full) for i, (full, folded) in enumerate(stages))
                for n in range(len(stages) + 1)]

    def fold_threshold(self, folded=0):
        """The narrowest bar (logical px at this scale) that keeps play/pause centred with
        ``folded`` stages folded (0: every button shown)."""
        need = max(self.px(self.BUTTON) + self.px(self.VOLUME), self.fold_widths()[folded])
        return 2 * self.px(self.MARGIN) + self.centre.sizeHint().width() + 2 * need

    def fit_width(self):
        """Keep play/pause on the centre line: the stages (the folds, then the optional
        buttons) give way in order while the bar is too narrow for both side clusters (each
        gets half of what the centre leaves)."""
        stages = self.stages()
        if not stages:
            return
        px = self.px
        margins = 2 * px(self.MARGIN)
        centre = self.centre.sizeHint().width()
        left = px(self.BUTTON) + px(self.VOLUME)
        room = (self.width() - margins - centre) // 2
        folded = next((n for n, right in enumerate(self.fold_widths()) if room >= max(left, right)), len(stages))
        for i, (full, replacement) in enumerate(stages):
            fold = i < folded
            for button in full:
                if button.isVisibleTo(self) == fold:
                    button.setVisible(not fold)
            for button in replacement:
                if button.isVisibleTo(self) != fold:
                    button.setVisible(fold)

    # ------------------------------------------------------------------ geometry
    def bar_rect(self):
        """Where the console sits: the bottom bar_height() logical px of the video, in global
        coordinates (tests and the user-guide capture place it with this too)."""
        video = self.player.video
        height = min(self.bar_height(), video.height())
        return QRect(video.mapToGlobal(QPoint(0, video.height() - height)), QSize(video.width(), height))

    def _report(self):
        covers = self.height() if self.isVisible() else 0
        if covers != self._covers:
            self._covers = covers
            self.player.console_covers(covers)

    def showEvent(self, event):
        super().showEvent(event)
        self._report()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._report()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_width()
        self._report()

    def eventFilter(self, watched, event):
        kind = event.type()
        if watched is self.player and kind == QEvent.Type.Show:
            self.timer.start()
            self.update_visibility()
        elif watched is self.player and kind == QEvent.Type.Hide:  # includes minimize
            self.timer.stop()
            self.hide()
            self.show_pointer(True)
        elif kind in (QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.WindowStateChange) and self.timer.isActive():
            self.update_visibility()
        return False

    def paintEvent(self, event):
        # A solid ink surface with a hairline on top, not a shade fading into the picture.
        painter = QPainter(self)
        surface = QColor(T.SURFACE_BASE)
        surface.setAlpha(self.SURFACE_ALPHA)
        painter.fillRect(self.rect(), surface)
        painter.fillRect(QRect(0, 0, self.width(), 1), QColor(T.SEPARATOR))

    def update_visibility(self):
        p = self.player
        if getattr(getattr(p, 'attached_overlay', None), 'mode', None) == 'attached':
            # Detaching always hides and re-shows the player, restarting this.
            self.hide()
            self.timer.stop()
            self.show_pointer(True)
            return
        self.apply_scale(ui_scale(p))
        cursor = QCursor.pos()
        inside = p.video.rect().contains(p.video.mapFromGlobal(cursor))
        if cursor != self.last_cursor:
            self.last_cursor = cursor
            if inside:
                self.last_move = time.monotonic()
        idle = time.monotonic() - self.last_move >= self.IDLE_HIDE
        shown = (p.isVisible() and p.video.isVisible() and not p.isMinimized()
                 and not getattr(p, 'video_covered', False))     # the preparation screen covers it
        playing = p.loaded and not p.paused
        active = QApplication.activeWindow() in (p, self, p.settings_menu)
        visible = shown and active and (not playing or self.underMouse() or p.settings_menu.isVisible() or not idle)
        # Any movement shows the pointer again (within one 100 ms tick); a
        # paused video, an open menu or the pointer resting on the bar keep it.
        self.show_pointer(not (shown and playing and inside and idle and not self.underMouse()
                               and not p.settings_menu.isVisible() and QApplication.activePopupWidget() is None))
        rect = self.bar_rect()
        if rect != self.geometry():
            self.setGeometry(rect)
        if self.isVisible() != visible:
            self.setVisible(visible)
        if p.settings_menu.isVisible():
            p.settings_menu.fit()
        self.sync()

    def show_pointer(self, visible):
        """Show or hide the mouse pointer over the video (only the video: the
        bar, menus and dialogs keep theirs). Unset, the video shows its window's
        cursor again (the busy cursor of a folder scan)."""
        if visible != self.pointer_hidden:
            return
        self.pointer_hidden = not visible
        video = self.player.video
        if visible:
            video.unsetCursor()
        else:
            video.setCursor(Qt.CursorShape.BlankCursor)

    def sync(self, *_):
        """Reflect player state; only touches widgets when it changes (setIcon
        and setStyleSheet repaint/repolish even for identical values)."""
        p = self.player
        playing = p.loaded and not p.paused
        state = (playing, p.subtitles.currentData() != 'no', p.isFullScreen(), p.isMaximized())
        if state == self.state:
            return
        self.state = state
        _, captions, fullscreen, maximized = state
        label = p.key_tip('Pause' if playing else 'Play', 'pause', 'k')
        p.play.setIcon(icon('pause' if playing else 'play'))
        p.play.setAccessibleName(label)
        p.play.setToolTip(label)
        p.cc.setStyleSheet(ON_STYLE if captions else '')
        label = p.key_tip('Exit full screen' if fullscreen else 'Full screen', 'fullscreen', 'f')
        p.fullscreen_button.setIcon(icon('fullscreen-exit' if fullscreen else 'fullscreen'))
        p.fullscreen_button.setAccessibleName(label)
        p.fullscreen_button.setToolTip(label)
        # Theater maximises the window or restores it; in full screen it leaves full screen for
        # the maximised window (toggle_theater). It stays Theater mode: Exit full screen is the
        # full-screen button's alone. Its glyph says which way it goes.
        label = p.key_tip('Theater mode', 'theater', 't')
        p.theater_button.setIcon(icon('window-restore' if maximized and not fullscreen else 'window-maximize'))
        p.theater_button.setAccessibleName(label)
        p.theater_button.setToolTip(label)

    def label_mute(self, muted=None):
        """The mute button says what a click does: Unmute while muted (glyph, name and tooltip)."""
        p = self.player
        muted = p.mute.isChecked() if muted is None else muted
        label = p.key_tip('Unmute' if muted else 'Mute', 'mute', 'm')
        p.mute.setIcon(icon('volume-off' if muted else 'volume-high'))
        p.mute.setAccessibleName(label)
        p.mute.setToolTip(label)


def install(player):
    """Build the window's layout around the setting models and the hidden advanced controls (no sidebar):
    the menus drive those models, which keep the saved choices."""
    p = player
    p.legacy_root = p.takeCentralWidget()
    p.legacy_root.hide()
    p.legacy_root.setParent(p)
    p.source_dialog = QDialog(p)
    p.source_dialog.setWindowTitle('Open video')
    p.source_dialog.resize(720, 90)
    layout = QVBoxLayout(p.source_dialog)
    p.header.setParent(p.source_dialog)
    layout.addWidget(p.header)
    menu_class = p.settings_menu_class or SettingsMenu
    if menu_class.ADVANCED:
        # Only what no gear menu has (window.advanced_panel); the sidebar's other widgets stay
        # hidden models in the legacy root, as in the Local Player.
        p.advanced = QDialog(p)
        p.advanced.setWindowTitle('Advanced picture settings')
        layout = QVBoxLayout(p.advanced)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.addWidget(p.advanced_panel)
        layout.addStretch()
        p.advanced.resize(380, 420)
    else:
        # The sidebar's widgets stay as hidden models (speed, subtitles, picture
        # settings) inside the hidden legacy root; nothing shows them.
        p.advanced = None
    # The Rescale pipeline editor (design 11.18), opened from the Rescale row's arrow in both players.
    from .pipeline_editor import PipelineEditor
    p.pipeline_editor = PipelineEditor(p)
    # The Your shaders window (design 11.32), opened from Post-processing ▸ Your shaders in both players.
    from .user_shader_editor import ShaderEditor
    p.shader_editor = ShaderEditor(p)
    root = QWidget()
    outer = QVBoxLayout(root)
    outer.setContentsMargins(0, 0, 0, 0)
    outer.setSpacing(0)
    outer.addWidget(p.error_banner)
    # A newer release, while nothing plays (luxacris.release_check); hidden until then.
    p.notice_banner = NoticeBanner(lambda: p.refocus_content())
    p.notice_banner.hide()
    outer.addWidget(p.notice_banner)
    # Why this window cannot be reached (the browser connection, hand-offs); hidden until then.
    p.message_banner = MessageBanner(lambda: p.refocus_content())
    p.message_banner.hide()
    outer.addWidget(p.message_banner)
    # Settings that are not being saved (luxacris.settings_check), a banner of its own; hidden until then.
    p.settings_banner = MessageBanner(lambda: p.refocus_content())
    p.settings_banner.hide()
    outer.addWidget(p.settings_banner)
    outer.addWidget(p.central_content(), 1)
    p.video.setStyleSheet('background: black;')
    p.setCentralWidget(root)
    p.settings_menu = menu_class(p)
    p.controls = Controls(p)
    p.resize(1280, 750)
    p.setMinimumSize(640, 380)
    p.video.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
    def context(point):
        menu = QMenu(p)
        p.context_actions(menu)
        menu.exec(p.video.mapToGlobal(point))
        menu.deleteLater()      # one per right-click: none is kept
    p.video.customContextMenuRequested.connect(context)


def default_context_actions(p, menu):
    """The YouTube player's video context menu: the local player's Window size and Screenshot entries among its
    own."""
    menu.addAction('Open URL…\tCtrl+L', p.show_source)
    menu.addAction('Open file…\tCtrl+O', p.open_file)
    menu.addSeparator()
    menu.addAction('Settings', p.settings_menu.toggle)
    p.add_window_sizes(menu)
    p.add_on_top(menu)
    info = menu.addAction('Playback info\tI', p.toggle_info)
    info.setCheckable(True)
    info.setChecked(p.info_visible)
    menu.addAction('Advanced…', p.advanced.show)
    menu.addAction('Playback log', p.show_log)
    def setup():
        # One guide per player: reopening shows the existing one again
        # instead of stacking another non-modal copy.
        if getattr(p, 'extension_setup', None) is None:
            from .extension_setup import ExtensionSetup
            p.extension_setup = ExtensionSetup(p)
        p.extension_setup.show()
        p.extension_setup.raise_()
        p.extension_setup.activateWindow()
    menu.addAction('Browser setup…', setup)
    view_of(p).add_shot_actions(menu)
    menu.addSeparator()
    from . import about
    menu.addAction('User guide', lambda: about.show_guide(p))
    menu.addAction('About…', lambda: about.show_about(p, 'Lux Acris for the browser'))
