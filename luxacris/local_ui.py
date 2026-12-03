# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Local player widgets: the home page (idle state) and the settings popup pages.

Both talk to the window only through its public methods (local_app), so the
same pages drive tests, keyboard and mouse.
"""
import itertools
import os
from pathlib import Path
import threading
import weakref

import time

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QApplication, QBoxLayout, QFileDialog, QHBoxLayout, QLabel, QListWidget,
                               QListWidgetItem, QMenu, QMessageBox, QPushButton, QSizePolicy, QSpacerItem,
                               QVBoxLayout, QWidget)

from . import design_tokens as T
from . import icons
from .player_ui import RingButton as _RingButton, time_font
from .brand import lockup_label
from .config import clock_text
from . import home_tour
from . import display_menu
from .display_menu import DISPLAY_PAGES
from .display_output import DEFAULT_SUB_WHITE, SUB_WHITES, same_path, sub_white
from .local_audio import CHANNELS, OUTPUT_PATHS, PASSTHROUGH
from .local_audio import ENCODE_NAME, RECEIVER_DECODES, RELEASE_AFTER, encoded_layout, is_bitstreaming, output_layout
from .local_features import ANCHORS
from .local_library import Entry
from .local_media import DISC_KINDS, SUBTITLE_MODES, episode_text, media_name
from .subtitles import language, language_name
from .local_view import ViewFeature
from .local_queue import group_recent, key as queue_key, next_episode
from .local_speed import SpeedControl
from .step_slider import StepSlider
from .player_ui import ON_STYLE, SettingsMenu, delay_text, icon, row_named


# ---------------------------------------------------------------- home page

def remaining_text(entry):
    """"42 min left", "1 h 5 min left", "Watched", or the length when not started."""
    if entry.watched:
        return 'Watched'
    duration = entry.duration or 0
    if duration <= 0:
        return ''
    left = entry.remaining if entry.position > 0 else duration

    def span(seconds):
        minutes = max(1, round(seconds / 60))
        hours, minutes = divmod(minutes, 60)
        return f'{hours} h {minutes} min' if hours else f'{minutes} min'
    if entry.position <= 0:
        return span(duration)
    return '<1 min left' if left < 60 else f'{span(left)} left'


def progress_fraction(entry):
    if entry.watched:
        return 1.0
    if not entry.duration:
        return 0.0
    return max(0.0, min(1.0, entry.position / entry.duration))


def elided(metrics, text, width, keep=''):
    """`text` cut in the middle to `width`; `keep` (an episode code in it) stays whole: the text is
    cut before it and after it instead, each cut marked."""
    at = text.find(keep) if keep else -1
    if at >= 0 and metrics.horizontalAdvance(text) <= width:
        return text           # Qt's own cut can still take a character where the text just fits
    if at < 0:
        return metrics.elidedText(text, Qt.TextElideMode.ElideMiddle, width)
    before, after = text[:at], text[at + len(keep):]
    right, dots = Qt.TextElideMode.ElideRight, metrics.horizontalAdvance('\u2026')
    room = width - metrics.horizontalAdvance(keep)
    if metrics.horizontalAdvance(before) <= room - dots:
        # Qt gives nothing, not its mark, where the room is about the mark's own width.
        tail = metrics.elidedText(after, right, room - metrics.horizontalAdvance(before))
        shown = before + keep + tail
        if (tail or not after) and metrics.horizontalAdvance(shown) <= width:
            return shown
    # A mark after the code only when something follows it. The parts' widths can add up a pixel
    # short of the joined text's: then a pixel less for the text before the code.
    mark = '\u2026' if after else ''
    for less in range(3):
        head = metrics.elidedText(before, right, room - metrics.horizontalAdvance(mark) - less)
        shown = (head or ('\u2026' if before else '')) + keep + mark
        if metrics.horizontalAdvance(shown) <= width:
            break
    return shown


class ElidedLabel(QWidget):
    """One line of text, elided in the middle for long file names. `keep` (an episode code in the
    name) stays whole: the name is cut before it and after it instead."""

    def __init__(self, text='', role=T.TYPE_BODY, color=T.TEXT_PRIMARY, parent=None, keep=''):
        super().__init__(parent)
        self.text = text
        self.keep = keep
        self.color = QColor(color)
        size, weight = role
        self.setStyleSheet(f'font-size: {size}px; font-weight: {weight};')
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setToolTip(text)

    def event(self, event):
        handled = super().event(event)
        if event.type() in (QEvent.Type.Polish, QEvent.Type.FontChange):
            self.setFixedHeight(self.fontMetrics().height() + 2)
        return handled

    def setText(self, text):
        self.text = text
        self.setToolTip(text)
        self.update()

    def sizeHint(self):
        return QSize(200, self.height())

    def shown(self):
        """The text as it fits the label's width."""
        return elided(self.fontMetrics(), self.text, self.width(), self.keep)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setPen(self.color)
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self.shown())


class ProgressLine(QWidget):
    """How far a recent entry was watched: a thin line under it, yellow (watched: ink)."""

    def __init__(self, fraction, watched, parent=None):
        super().__init__(parent)
        self.fraction = fraction
        self.watched = watched
        self.setFixedHeight(3)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(*T.rgb(T.TINT), T.TINT_PROGRESS_TRACK))
        width = round(self.width() * self.fraction)
        if width:
            painter.fillRect(QRect(0, 0, width, self.height()),
                             QColor(T.INK_400 if self.watched else T.ACCENT))


def disc_kind(entry):
    """'bluray'/'dvd' for a disc entry (a disc folder or image: the kind its extras keep, watched
    too, local_library.PERSISTENT_EXTRAS), else None."""
    kind = entry.extras.get('kind') if isinstance(entry.extras, dict) else None
    return kind if kind in DISC_KINDS else None


def row_name(entry):
    """(name, folder line) of a home row: a disc's name and kind, else the file's name and folder."""
    path = Path(entry.path)
    kind = disc_kind(entry)
    if kind:
        from .local_disc import KIND_NAMES, disc_name
        # A network or optical entry is not read (a dead share blocks, a disc spins up).
        return disc_name(path, kind, read=entry.verified), f'{KIND_NAMES[kind]} · {path.parent}'
    return media_name(path), str(path.parent)


class RecentRow(QWidget):
    sizeHintChanged = Signal()

    def __init__(self, entry, parent=None):
        super().__init__(parent)
        self.entry = entry
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setStyleSheet('background: transparent;')
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 9, 14, 9)
        layout.setSpacing(4)
        name, folder = row_name(entry)
        self.name = ElidedLabel(name, T.TYPE_BODY_STRONG, keep=episode_text(name))
        layout.addWidget(self.name)
        line = QHBoxLayout()
        layout.addLayout(line)
        line.setSpacing(12)
        self.folder = ElidedLabel(folder, T.TYPE_CAPTION, T.TEXT_SECONDARY)
        line.addWidget(self.folder, 1)
        self.remaining = QLabel(remaining_text(entry))
        self.remaining.setStyleSheet(f'color: {T.TEXT_SECONDARY}; font-size: {T.TYPE_CAPTION[0]}px;')
        line.addWidget(self.remaining)
        self.progress = ProgressLine(progress_fraction(entry), entry.watched)
        layout.addWidget(self.progress)

    def event(self, event):
        handled = super().event(event)
        if event.type() == QEvent.Type.LayoutRequest:
            self.sizeHintChanged.emit()
        return handled


class RingButton(_RingButton):
    """A home-page button (its colours, a glyph) with the focus ring outside it (player_ui.RingButton)."""
    RADIUS = 8

    def __init__(self, text, background, color, hover, pressed, glyph_color, glyph, primary=False):
        weight = T.TYPE_BODY_STRONG[1] if primary else T.TYPE_BODY[1]
        super().__init__(text, f'background: {background}; color: {color}; font-weight: {weight}; '
                               'padding: 11px 20px; border: none;', radius=self.RADIUS,
                         hover=f'background: {hover};', pressed=f'background: {pressed};')
        self.setObjectName('primary' if primary else 'secondary')
        self.setIcon(icons.icon('mdi6.' + glyph, color=glyph_color, color_active=glyph_color))
        self.setIconSize(QSize(20, 20))


class RecentList(QListWidget):
    """Continue watching and Watched: Enter/double-click opens, Delete removes. The current row
    shows the 2 px focus ring while the list has the keyboard (design-code 2), drawn on the row's
    edge (the rows are on the base surface, never on yellow)."""
    openRequested = Signal(str)
    removeRequested = Signal(str)
    RADIUS = 8
    ITEM_MARGIN = 2

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('recentList')
        self._keyboard = False
        self.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setStyleSheet('QListWidget#recentList { background: transparent; border: none; outline: none; } '
                           f'QListWidget#recentList::item {{ border-radius: {self.RADIUS}px; margin: {self.ITEM_MARGIN}px 0; }} '
                           'QListWidget#recentList::item:hover { background: '
                           f'{T.rgba(T.TINT, T.TINT_LIST_HOVER)}; }} '
                           'QListWidget#recentList::item:selected { background: '
                           f'{T.rgba(T.TINT, T.TINT_LIST_SELECTED)}; }}')
        self.itemDoubleClicked.connect(self._double_clicked)

    def fit_rows(self):
        height = 2 * self.frameWidth()
        for index in range(self.count()):
            item = self.item(index)
            row = self.itemWidget(item)
            if isinstance(row, RecentRow):
                hint = row.sizeHint() + QSize(0, 2 * self.ITEM_MARGIN)
                if item.sizeHint() != hint:
                    item.setSizeHint(hint)
            height += item.sizeHint().height()
        self.setMaximumHeight(height)

    def _double_clicked(self, item):
        path = item.data(Qt.ItemDataRole.UserRole)
        if path:                       # the Watched heading carries none
            self.openRequested.emit(path)

    def ring_shown(self):
        item = self.currentItem()
        return self._keyboard and item is not None and bool(item.flags() & Qt.ItemFlag.ItemIsSelectable)

    def focusOutEvent(self, event):
        self._keyboard = False
        super().focusOutEvent(event)
        self.viewport().update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.ring_shown():
            painter = QPainter(self.viewport())
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QPen(QColor(T.FOCUS_RING), 2))
            rect = QRectF(self.visualItemRect(self.currentItem())).adjusted(1, 3, -1, -3)   # inside its 2 px margin
            painter.drawRoundedRect(rect, self.RADIUS, self.RADIUS)

    def currentChanged(self, current, previous):
        super().currentChanged(current, previous)
        self.viewport().update()

    def current_path(self):
        item = self.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def focusInEvent(self, event):
        self._keyboard = event.reason() != Qt.FocusReason.MouseFocusReason
        super().focusInEvent(event)
        self.viewport().update()
        item = self.currentItem()
        if item is None or not item.flags() & Qt.ItemFlag.ItemIsSelectable:
            # Keyboard focus always has a row to show the ring on (a heading is not one).
            row = next((i for i in range(self.count()) if self.item(i).flags() & Qt.ItemFlag.ItemIsSelectable), None)
            if row is not None:
                self.setCurrentRow(row)

    def keyPressEvent(self, event):
        self._keyboard = True          # a click focused it: the keys bring the ring
        self.viewport().update()
        path = self.current_path()
        acts = event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Delete) and path
        if acts and event.isAutoRepeat():
            return                     # a held key opens or removes one entry, not the next ones too
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and path:
            self.openRequested.emit(path)
        elif event.key() == Qt.Key.Key_Delete and path:
            self.removeRequested.emit(path)
        else:
            super().keyPressEvent(event)


class NextEpisodeRelay(QObject):
    """Lives as long as the application (GUI thread): carries the worker's
    results to the pages, which may be gone by then."""
    found = Signal(int, int, str, str, str)   # page token, generation, watched episode, next episode, label

    def __init__(self, worker, parent):
        super().__init__(parent)
        self.worker = worker
        self.found.connect(self.deliver)

    def deliver(self, token, generation, path, following, text):
        page = self.worker.page(token)
        if page is not None:
            try:
                page._next_found(generation, path, following, text)
            except RuntimeError:  # deleted between the lookup and the call
                self.worker.unregister(token)


class NextEpisodeWorker:
    """Finds the episodes after watched ones off the GUI thread: the folders are
    often on a NAS, which can take seconds to answer (or never). One thread for
    every home page; each page keeps only its latest request, so a hung share
    never piles up threads."""

    def __init__(self):
        self.lock = threading.Condition()
        self.requests = {}    # token -> (generation, paths) waiting for the thread
        self.pages = {}       # token -> weakref to the page (closed pages are removed)
        self.tokens = itertools.count(1)
        self.relay = None
        self.thread = None

    def register(self, page):
        token = next(self.tokens)
        with self.lock:
            self.pages[token] = weakref.ref(page)
        page.destroyed.connect(lambda *args, token=token: self.unregister(token))
        return token

    def unregister(self, token):
        with self.lock:
            self.pages.pop(token, None)
            self.requests.pop(token, None)

    def page(self, token):
        with self.lock:
            ref = self.pages.get(token)
        return ref() if ref is not None else None

    def _relay(self):
        """The app-lifetime relay (created on the GUI thread)."""
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        if self.relay is not None and self.relay[0] is app:
            try:
                self.relay[1].objectName()
                return self.relay[1]
            except RuntimeError:  # deleted with its application
                pass
        self.relay = (app, NextEpisodeRelay(self, app))
        return self.relay[1]

    def request(self, token, generation, paths):
        """Replace the page's waiting request (nothing to look up: drop it)."""
        relay = self._relay() if paths else None
        with self.lock:
            if not paths or token not in self.pages:
                self.requests.pop(token, None)
                return
            self.requests[token] = (generation, list(paths), relay)
            if self.thread is None or not self.thread.is_alive():
                self.thread = threading.Thread(target=self._run, name='luxacris-next-episode', daemon=True)
                self.thread.start()
            self.lock.notify()

    def _run(self):
        while True:
            with self.lock:
                while not self.requests:
                    self.lock.wait()
                token = next(iter(self.requests))
                generation, paths, relay = self.requests.pop(token)
            for path in paths:
                with self.lock:
                    if token not in self.pages or token in self.requests:
                        break  # closed, or a newer list replaced this one
                try:
                    found = next_episode(path)
                except OSError:
                    found = None
                if found is not None:
                    try:
                        relay.found.emit(token, generation, path, *found)
                    except RuntimeError:  # the application is shutting down
                        break


NEXT_EPISODES = NextEpisodeWorker()


# One name for each way to open (names.md): the home page's buttons, both
# right-click menus, the key table and the guide.
OPEN_FILE, OPEN_FOLDER, OPEN_URL = 'Open file…', 'Open folder…', 'Open URL…'
CONTINUE_WATCHING, WATCHED = 'Continue watching', 'Watched'


class UpNextCard(QWidget):
    """Up next on the picture (LocalPlayerWindow._start_up_next): a tool window of the player at the
    picture's bottom left, above the console's place (the settings sheet opens on the right),
    never activated and never focused (the console's rule: the keys stay the player window's). It
    names what plays next, counts down, and has Play now and Cancel, which name their keys (N and
    Esc by default). Shown while the countdown runs and the video page shows, and only while the player
    is the active window, as the console: a window of the player shown over another app's window
    lifts the player above it. Hidden with the window, while it is minimized and on the home page.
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
        from .player_ui import Controls, ui_scale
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


class HomePage(QWidget):
    """Shown whenever nothing is loaded: the open buttons, Continue watching and Watched."""
    openRequested = Signal(str)
    openDialogRequested = Signal()
    refreshed = Signal()                      # the list was rebuilt (history may have changed)
    LIMIT = 12
    GROUP_FETCH = 4  # recent entries read per row: a show's episodes fold into one row

    def __init__(self, window):
        super().__init__()
        self.window = window
        self.members = {}   # row path key -> library paths it stands for (a show's episodes)
        self.generation = 0
        self.next_token = NEXT_EPISODES.register(self)
        self.setObjectName('homePage')
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setStyleSheet(f'QWidget#homePage {{ background: {T.SURFACE_BASE}; }}')
        outer = QHBoxLayout(self)
        outer.setContentsMargins(24, 24, 24, 24)
        outer.addStretch(1)
        column = QWidget()
        column.setMaximumWidth(760)
        column.setMinimumWidth(320)
        outer.addWidget(column, 6)
        outer.addStretch(1)
        self.column = layout = QVBoxLayout(column)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addStretch(1)
        # The brand, once on this page: the lockup (mark + wordmark outlines), never typed.
        self.brand = lockup_label(44)
        layout.addWidget(self.brand)
        layout.addSpacing(6)
        self.tagline = QLabel('Your films and series with the GPU picture chain, HDR and bitstream audio.')
        self.tagline.setWordWrap(True)
        self.tagline.setStyleSheet(f'color: {T.TEXT_SECONDARY}; font-size: {T.TYPE_BODY[0]}px;')
        layout.addWidget(self.tagline)
        self.gaps = [QSpacerItem(0, 22), QSpacerItem(0, 34)]  # shrink on small windows
        layout.addSpacerItem(self.gaps[0])
        # Open file…, Open folder…, Open URL…: the names of the menus and the keys (one name for
        # each, names.md), side by side, or one under another in a narrow window (_flow).
        self.actions = actions = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        layout.addLayout(actions)
        actions.setSpacing(14 - 2 * RingButton.MARGIN)
        actions.setContentsMargins(-RingButton.MARGIN, 0, 0, 0)
        self.open_button = RingButton(OPEN_FILE, T.ACCENT, T.TEXT_ON_ACCENT, T.ACCENT_HOVER, T.ACCENT_PRESSED,
                                      T.TEXT_ON_ACCENT, 'file-video-outline', primary=True)
        self.open_button.clicked.connect(self.openDialogRequested.emit)
        self.folder_button = RingButton(OPEN_FOLDER, T.SURFACE_RAISED, T.TEXT_PRIMARY, T.SURFACE_HOVER,
                                        T.SURFACE_OVERLAY, T.TEXT_PRIMARY, 'folder-open-outline')
        self.folder_button.clicked.connect(lambda: self.window.open_folder())
        self.url_button = RingButton(OPEN_URL, T.SURFACE_RAISED, T.TEXT_PRIMARY, T.SURFACE_HOVER,
                                     T.SURFACE_OVERLAY, T.TEXT_PRIMARY, 'web')
        self.url_button.clicked.connect(lambda: self.window.open_url())
        self.open_buttons = (self.open_button, self.folder_button, self.url_button)
        for button in self.open_buttons:
            actions.addWidget(button, 0, Qt.AlignmentFlag.AlignLeft)
        actions.addStretch()
        self.label_buttons({})
        layout.addSpacing(6)
        self.drop_hint = QLabel('or drop a file, a folder or a playlist here')
        self.drop_hint.setStyleSheet(f'color: {T.TEXT_SECONDARY};')
        layout.addWidget(self.drop_hint)
        layout.addSpacerItem(self.gaps[1])
        # The first-run tour (home_tour): above Continue watching until Done or Hide the tour
        self.tour = None
        self.tour_gap = QSpacerItem(0, 0)
        if not home_tour.done(getattr(window, 'settings', None)):
            self.tour = home_tour.HomeTour(self._key_text)
            self.tour.finished.connect(self.end_tour)
            layout.addWidget(self.tour)
            self.tour_gap.changeSize(0, 28)
        layout.addSpacerItem(self.tour_gap)
        self.recent_title = QLabel(CONTINUE_WATCHING)
        self.recent_title.setStyleSheet(self.HEADING_STYLE)
        layout.addWidget(self.recent_title)
        layout.addSpacing(8)
        self.list = RecentList()
        self.list.openRequested.connect(self.openRequested.emit)
        self.list.removeRequested.connect(self.remove)
        # Continue watching takes the remaining height (up to its own rows); the
        # stretches above and below only center a short list or the empty state.
        layout.addWidget(self.list, 20)
        self.empty = QLabel('Videos you play appear here, ready to continue where you stopped.')
        self.empty.setWordWrap(True)
        self.empty.setStyleSheet(f'color: {T.TEXT_SECONDARY};')
        layout.addWidget(self.empty)
        layout.addStretch(1)
        # The player's messages while nothing plays (mpv's OSD is not on screen here): over the
        # page's foot, outside the layout, so the list never moves (say()).
        self.message = QLabel(self)
        self.message.setObjectName('homeMessage')
        self.message.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)   # the list under it still takes clicks
        self.message.setWordWrap(True)
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        self.message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.message.setStyleSheet(f'QLabel#homeMessage {{ background: {T.SURFACE_OVERLAY}; color: {T.TEXT_PRIMARY}; '
                                   f'border-radius: 8px; padding: 10px 16px; }}')
        self.message.hide()
        self.message_timer = QTimer(self)
        self.message_timer.setSingleShot(True)
        self.message_timer.timeout.connect(self.message.hide)
        # Remove from list's notice at the page's foot: the name and Undo (Ctrl+Z) for UNDO_MS.
        self.undo_bar = QWidget(self)
        self.undo_bar.setObjectName('homeUndo')
        self.undo_bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.undo_bar.setStyleSheet(
            f'QWidget#homeUndo {{ background: {T.SURFACE_OVERLAY}; border-radius: 8px; }} '
            f'QLabel {{ color: {T.TEXT_PRIMARY}; background: transparent; }} '
            f'QPushButton {{ color: {T.TEXT_PRIMARY}; background: transparent; border: 1px solid {T.BORDER_CONTROL}; '
            f'border-radius: 8px; padding: 6px 10px; }} '
            f'QPushButton:hover {{ background: {T.rgba(T.TINT, T.TINT_HOVER)}; }}')
        bar = QHBoxLayout(self.undo_bar)
        bar.setContentsMargins(16, 6, 6, 6)
        bar.setSpacing(12)
        self.undo_text = QLabel()
        self.undo_text.setTextFormat(Qt.TextFormat.PlainText)
        bar.addWidget(self.undo_text, 1)
        self.undo_button = QPushButton('Undo')
        self.undo_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)    # the keys stay on the list (Ctrl+Z)
        self.undo_button.clicked.connect(lambda _=False: self.undo_remove())
        bar.addWidget(self.undo_button)
        self.undo_bar.hide()
        self.undo = None           # (what Library.take returned, the row's index, its files) while the notice shows
        self.undo_full = ''        # the notice's text before it is cut to the bar's width
        self.undo_timer = QTimer(self)
        self.undo_timer.setSingleShot(True)
        self.undo_timer.timeout.connect(self._undo_lapsed)
        self.entries = []          # in the order shown: Continue watching, then Watched
        self.recency = []
        self.heading = None        # the Watched heading row, while both sections show
        self.next_labels = {}      # next episode path -> "Next episode" (_next_found)
        self.set_entries([])

    def _key_text(self, action):
        """The key in effect for a local_keys action, '' before the keys exist or when it has none."""
        return self.window.key_text(action) if getattr(self.window, 'keymap', None) is not None else ''

    def end_tour(self):
        """Done or Hide the tour: away for good (home_tour.DONE_SETTING); the keyboard goes to the page."""
        if self.tour is None:
            return
        focused = self.window.focusWidget() if hasattr(self.window, 'focusWidget') else None
        had_focus = focused is not None and self.tour.isAncestorOf(focused)
        self.window.settings.setValue(home_tour.DONE_SETTING, True)
        if had_focus:
            self.focus_list(home_tour.keyboard_reason(focused))     # before the tour's buttons go
        self.tour.hide()
        self.tour.deleteLater()
        self.tour = None
        self.tour_gap.changeSize(0, 0)
        self.column.invalidate()

    HEADING_STYLE = (f'font-family: "{T.FONT_FAMILY_DISPLAY}"; font-size: {T.TYPE_SUBTITLE[0]}px; '
                     f'font-weight: {T.TYPE_SUBTITLE[1]};')
    MESSAGE_MIN_MS = 4000      # off the picture a message is easier to miss: at least this long
    MESSAGE_WIDTH = 640

    def say(self, text, ms=2000):
        """A player message (show_text while the home page shows) for `ms`, at least MESSAGE_MIN_MS."""
        self.message.setText(text)
        self._place_message()
        self.message.show()
        self.message_timer.start(max(int(ms), self.MESSAGE_MIN_MS))

    def message_text(self):
        return self.message.text() if not self.message.isHidden() else ''

    def _place_message(self):
        """The message over the page's foot; above the Undo notice while that shows."""
        bottom = self.height() - 24
        if not self.undo_bar.isHidden():
            self.undo_text.setText(self.undo_full)
            hint = self.undo_bar.sizeHint()
            width = max(120, min(max(hint.width(), 360), self.MESSAGE_WIDTH, self.width() - 48))
            self.undo_bar.setGeometry((self.width() - width) // 2, max(0, bottom - hint.height()), width, hint.height())
            bottom = self.undo_bar.y() - 8
            # A long name is cut in the middle to the room beside Undo, never through its episode
            # code (the tooltip keeps it whole).
            margins = self.undo_bar.layout().contentsMargins()
            room = (width - margins.left() - margins.right() - self.undo_bar.layout().spacing()
                    - self.undo_button.sizeHint().width())
            self.undo_text.setText(elided(self.undo_text.fontMetrics(), self.undo_full, max(0, room),
                                          episode_text(self.undo_full)))
        self.message.ensurePolished()
        natural = self.message.fontMetrics().horizontalAdvance(self.message.text()) + 2 * 16 + 4   # its padding
        width = max(120, min(natural, self.MESSAGE_WIDTH, self.width() - 48))
        height = self.message.heightForWidth(width)
        self.message.setGeometry((self.width() - width) // 2, max(0, bottom - height), width, height)

    def label_buttons(self, keys):
        """The keys in effect in the buttons' tooltips ({'open_file': 'Ctrl+O', …})."""
        for button, name, action in ((self.open_button, OPEN_FILE, 'open_file'),
                                     (self.folder_button, OPEN_FOLDER, 'open_folder'),
                                     (self.url_button, OPEN_URL, 'open_url')):
            key = keys.get(action, '')
            button.setToolTip(f'{name} ({key})' if key else name)
            button.setAccessibleName(name)
            button.setAccessibleDescription(button.toolTip())

    def _flow(self):
        """Side by side where the column has room, else one under another."""
        needed = sum(b.sizeHint().width() for b in self.open_buttons) + 2 * self.actions.spacing()
        direction = (QBoxLayout.Direction.LeftToRight if self.column.parentWidget().width() >= needed
                     else QBoxLayout.Direction.TopToBottom)
        if self.actions.direction() != direction:
            self.actions.setDirection(direction)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._flow()
        compact = self.height() < 640
        if not self.message.isHidden() or not self.undo_bar.isHidden():
            self._place_message()
        self.tagline.setVisible(not compact)
        self.gaps[0].changeSize(0, 14 if compact else 22)
        self.gaps[1].changeSize(0, 18 if compact else 34)
        self._place_tour(compact)
        self.column.invalidate()

    TOUR_MIN_PAGE = 520      # below this height the tour waits (not put away) and Continue watching keeps its rows

    def _place_tour(self, compact):
        """The tour whole or not at all: its card never squeezed (its text's height at this width)."""
        if self.tour is None:
            return
        shown = self.height() >= self.TOUR_MIN_PAGE
        self.tour.setVisible(shown)
        self.tour_gap.changeSize(0, (18 if compact else 28) if shown else 0)
        width = self.column.parentWidget().width()
        if shown and width > 0:
            self.tour.setFixedHeight(self.tour.height_for(width))

    HEADING_HEIGHT = 48

    def set_entries(self, entries, row=0):
        """List `entries`, Continue watching (not finished) first and then Watched, and select
        entry `row` of that order (the newest, e.g. the file just closed)."""
        self.recency = list(entries)[:self.LIMIT]   # newest first, as Library.recent
        self.entries = self._sections(self.recency)
        self.members = {}
        self.generation += 1
        self._fill(row)

    @staticmethod
    def _sections(entries):
        """Unfinished entries first, then the watched ones, each newest first (stable)."""
        return [e for e in entries if not e.watched] + [e for e in entries if e.watched]

    def _fill(self, row=0):
        self.list.clear()
        self.heading = None
        continuing = sum(1 for e in self.entries if not e.watched)
        for index, entry in enumerate(self.entries):
            if index == continuing and continuing:
                self.heading = QListWidgetItem()
                self.heading.setFlags(Qt.ItemFlag.NoItemFlags)    # not a row: arrows pass it by
                self.heading.setSizeHint(QSize(300, self.HEADING_HEIGHT))
                self.list.addItem(self.heading)
                label = QLabel(WATCHED)
                label.setObjectName('homeHeading')
                label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom)
                label.setStyleSheet(self.HEADING_STYLE + ' padding-bottom: 8px;')
                self.list.setItemWidget(self.heading, label)
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, entry.path)
            item.setToolTip(entry.path)
            self.list.addItem(item)
            widget = RecentRow(entry)
            self.list.setItemWidget(item, widget)
            widget.sizeHintChanged.connect(self.list.fit_rows)
        if self.entries:
            self.list.setCurrentRow(self.list_row(max(0, min(row, len(self.entries) - 1))))
        self.list.fit_rows()
        self.list.setVisible(bool(self.entries))
        self.recent_title.setText(CONTINUE_WATCHING if continuing else WATCHED)
        self.recent_title.setVisible(bool(self.entries))
        self.empty.setVisible(not self.entries)

    def list_row(self, index):
        """The list row of entry `index` (the Watched heading sits between the two sections)."""
        heading = self.list.row(self.heading) if self.heading is not None else None
        return index + (1 if heading is not None and index >= heading else 0)

    def entry_index(self, row):
        """The entry shown on list row `row` (None for the heading)."""
        heading = self.list.row(self.heading) if self.heading is not None else None
        if heading is not None and row == heading:
            return None
        return row - (1 if heading is not None and row > heading else 0)

    def section_of(self, path):
        """'continue' or 'watched' for a listed path, None when not listed."""
        entry = next((e for e in self.entries if e.path == path), None)
        return None if entry is None else 'watched' if entry.watched else 'continue'

    def refresh(self, row=0):
        """Continue watching: one row per film, one per show (its newest episode; its next one,
        "Next episode", once that one was watched)."""
        library = getattr(self.window, 'library', None)
        entries = library.recent(self.LIMIT * self.GROUP_FETCH) if library is not None else []
        groups = group_recent(entries, self.LIMIT)
        self.next_labels = {}
        self.set_entries([group.entry for group in groups], row)
        self.members = {queue_key(group.entry.path): group.members for group in groups}
        self._find_next([group.entry.path for group in groups if group.show is not None and group.entry.watched])
        self.refreshed.emit()

    def _find_next(self, paths):
        """Look up the episodes after watched ones (NextEpisodeWorker)."""
        NEXT_EPISODES.request(self.next_token, self.generation, paths)

    def _next_found(self, generation, path, following, text):
        """A show row now offers its next episode (Enter opens it): something to continue, so it
        moves from Watched to the end of Continue watching."""
        if generation != self.generation:
            return
        index = next((i for i, e in enumerate(self.recency) if e.path == path), None)
        if index is None:
            return
        selected = self.list.current_path()
        entry = Entry(path=following, size=-1)
        self.next_labels[following] = text
        self.recency[index] = entry      # keeps its place among the newest
        self.entries = self._sections(self.recency)
        self.members[queue_key(following)] = self.members.pop(queue_key(path), [path])
        self._fill()
        paths = [e.path for e in self.entries]
        keep = following if selected == path else selected
        if keep in paths:
            self.list.setCurrentRow(self.list_row(paths.index(keep)))
        for row in range(self.list.count()):
            item = self.list.item(row)
            label = self.next_labels.get(item.data(Qt.ItemDataRole.UserRole))
            widget = self.list.itemWidget(item)
            if label and getattr(widget, 'remaining', None) is not None:
                widget.remaining.setText(label)

    UNDO_MS = 10000            # Remove from list's Undo is offered this long

    def remove(self, path):
        """Forget a row: a show's row forgets all of its episodes. The notice at the page's foot
        names it and offers Undo (Ctrl+Z) for UNDO_MS: what was stored comes back as it was."""
        library = getattr(self.window, 'library', None)
        entry = next((e for e in self.entries if e.path == path), None)
        name = row_name(entry)[0] if entry is not None else media_name(path)
        members = self.members.get(queue_key(path), [path])
        taken = library.take(members) if library is not None else {}
        index = self.entry_index(self.list.currentRow()) if self.list.currentRow() >= 0 else 0
        index = max(0, index or 0)
        self.refresh(index)  # the next entry takes the removed one's place
        if taken:
            self.undo = (taken, index, list(members))
            self.undo_full = f'Removed from the list: {name}'
            self.undo_text.setText(self.undo_full)
            self.undo_text.setToolTip(self.undo_full)
            key = self._key_text('undo_remove')
            self.undo_button.setToolTip(f'Undo ({key})' if key else 'Undo')
            self.undo_button.setAccessibleName(f'Undo: put {name} back')
            self.undo_bar.show()
            self._place_message()
            self.undo_timer.start(self.UNDO_MS)

    def undo_offered(self):
        return self.undo is not None

    def undo_remove(self):
        """Undo: the last removed row comes back, selected where it was. False when the notice is gone."""
        if self.undo is None:
            return False
        (taken, index, members), self.undo = self.undo, None
        self.undo_timer.stop()
        self.undo_bar.hide()
        library = getattr(self.window, 'library', None)
        if library is not None:
            library.put_back(taken)
        self.refresh(index)
        # Selected by its files: a show's row comes back under its watched episode and moves to its
        # next episode once that is found (_next_found keeps the selection on it).
        removed, paths = set(members), [e.path for e in self.entries]
        back = next((p for p in paths if removed & set(self.members.get(queue_key(p), [p]))), None)
        if back is not None:
            self.list.setCurrentRow(self.list_row(paths.index(back)))
        if not self.message.isHidden():
            self._place_message()
        return True

    def _undo_lapsed(self):
        self.undo = None
        self.undo_bar.hide()
        if not self.message.isHidden():
            self._place_message()

    def clear(self):
        self._undo_lapsed()      # nothing to put back into a cleared history
        library = getattr(self.window, 'library', None)
        if library is not None:
            library.clear()
        for feature in getattr(self.window, 'features', ()):
            feature.history_cleared()
        self.refresh()

    def clear_history(self):
        """Clear viewing history…: every position and track choice is lost, so it asks first."""
        if self.confirm_clear():
            self.clear()

    def confirm_clear(self):
        """The question before clearing (tests replace it; no dialog is shown there)."""
        answer = QMessageBox.question(
            self, 'Clear viewing history',
            'Forget where every video was left, its audio and subtitle choices, the Continue '
            'watching list and the seek-bar thumbnails? Settings are kept.',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Cancel)
        return answer == QMessageBox.StandardButton.Yes

    def focus_list(self, reason=Qt.FocusReason.OtherFocusReason):
        (self.list if self.entries else self.open_button).setFocus(reason)

    def context_menu(self, point=None):
        """The home page's own menu (the video surface's is hidden here)."""
        menu = QMenu(self)
        item = self.list.itemAt(self.list.viewport().mapFrom(self, point)) if point is not None else None
        path = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        if path:                         # a heading (Watched) has no file behind it
            self.list.setCurrentItem(item)
            menu.addAction('Open', lambda: self.openRequested.emit(path))
            menu.addAction('Open containing folder', lambda: _reveal(path))
            menu.addAction('Remove from list\tDel', lambda: self.remove(path))
            menu.addSeparator()
        # The keys in effect, as on the video's menu (the user may have moved them).
        hint = getattr(self.window, 'key_hint', lambda text, action: text)
        menu.addAction(hint(OPEN_FILE, 'open_file'), self.openDialogRequested.emit)
        menu.addAction(hint(OPEN_FOLDER, 'open_folder'), self.window.open_folder)
        menu.addAction(hint(OPEN_URL, 'open_url'), self.window.open_url)
        library = getattr(self.window, 'library', None)
        if self.entries or (library is not None and library.has_entries()):   # also only gone files
            menu.addSeparator()
            menu.addAction('Clear viewing history…', self.clear_history)
        menu.addSeparator()
        # The menus without a file (output device, HDR, screenshots…): the control bar
        # with its block buttons is hidden on this page.
        self.window.hint_blocks(self.window.settings_menu.add_settings_menu(menu))
        self.window.add_on_top(menu)
        return menu

    def contextMenuEvent(self, event):
        menu = self.context_menu(event.pos())
        self.window.home_menu(menu)   # key hints in effect and Keyboard shortcuts… (local_keys)
        menu.exec(event.globalPos())
        menu.deleteLater()            # one per right-click: none is kept


def _reveal(path):
    """Show the file in Explorer (the folder only if selecting is unavailable)."""
    if os.name == 'nt':
        import subprocess
        subprocess.Popen(['explorer', '/select,', os.path.normpath(path)])
    else:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(path).parent)))


# ---------------------------------------------------------------- settings popup

SPDIF_SHORT = {'ac3': 'AC3', 'eac3': 'E-AC3', 'dts': 'DTS', 'dts-hd': 'DTS-HD', 'truehd': 'TrueHD'}
CHANNELS_SHORT = {'auto-safe': 'Windows', 'auto': 'Device max', 'stereo': 'Stereo', '5.1': '5.1', '7.1': '7.1'}


def passthrough_value(codes):
    if not codes:
        return 'Off'
    if len(codes) == len(PASSTHROUGH):
        return 'All formats'
    if len(codes) > 2:
        return f'{len(codes)} formats'
    return ', '.join(SPDIF_SHORT[c] for c in codes)


# The menus: six blocks, each opened directly by its control-bar button, as (page, name,
# glyph); no main page (local-player-menus.md). The block list
# (BLOCK_LIST) is the overflow button's page in a narrow bar.
BLOCKS = (('audio', 'Audio', 'music-note-outline'), ('subtitles', 'Subtitles', 'subtitles-outline'),
          ('queue', 'Playlist', 'playlist-play'), ('video', 'Video', 'video-outline'),
          ('display', 'HDR', display_menu.MAIN_GLYPH), ('post', 'Post-processing', 'auto-fix'))
BLOCK_LIST = 'blocks'
OVERFLOW_NAME = 'Settings'    # the overflow button's tooltip, its page's title, the right-click submenu
AUDIO_PAGES = ('audio', 'audio_track', 'device', 'passthrough', 'channels', 'delay')
SUBTITLE_PAGES = ('subtitles', 'sub_track', 'sub_mode', 'sub_delay')
# The Video page (design 11.1): its rows, known pages first in this order, then
# any other 'video' row of a feature (local_features.ANCHORS) in feature order.
# Playback speed is no row: its inline control comes first (local_speed, design 11.24).
VIDEO_ORDER = ('chapters', 'editions', 'titles', 'view', 'refresh', 'input_range', 'output_range', 'icc',
               'previews', 'screenshots', 'addresses', 'versions')
# Where the colour profile file picker starts (Windows' own profiles).
COLOR_FOLDER = Path(os.environ.get('SystemRoot') or r'C:\Windows') / 'System32' / 'spool' / 'drivers' / 'color'
# One icon rule per menu page (design-code 5, local-player-menus.md "Icons"):
# - 'all': every row has a glyph: the six blocks' pages but Post-processing, the block list, the
#   playlist's folder pages and Size and position (the rows are places to go and things to do);
# - 'none': no row has a glyph or a tick: Post-processing (its rows run in the pipeline's order and
#   their switches say the state), the switch pages and the step pages;
# - 'choices' (every other page): only the choice rows carry a mark, the tick of the one in effect;
#   a link, a switch or a command on such a page has none.
# The back row's chevron is navigation, not an icon. The glyphs are the rows' own (reused);
# closed-caption is the captions button's alone (CC apart from the Subtitles button).
ICON_ALL = frozenset({BLOCK_LIST, 'audio', 'subtitles', 'queue', 'video', 'display', 'sub_style'})
ICON_NONE = frozenset({'post', 'passthrough', 'dolby_vision', 'delay', 'sub_delay'})
BACK_GLYPH = 'chevron-left'


def icon_rule(page):
    """'all', 'none' or 'choices': the icon rule of menu page ``page`` (ICON_ALL, ICON_NONE)."""
    if page in ICON_ALL or page.startswith('queue:'):
        return 'all'
    return 'none' if page in ICON_NONE else 'choices'
# Pages whose values follow mpv and Windows while open (design 10 R1): they are
# re-rendered when one of them changed (LocalSettingsMenu.refresh_values).
LIVE_PAGES = frozenset({BLOCK_LIST, *DISPLAY_PAGES, *AUDIO_PAGES, *SUBTITLE_PAGES,
                        'video', 'refresh', 'view', 'aspect', 'release', 'night', 'previews', 'icc',
                        'replaygain'})
DEFAULT_DEVICE_SECONDS = 2.0   # a page opened later than this re-reads the Windows default output


def device_short(name):
    """"HDMI TV (HDMI Audio)" → "HDMI TV"; pages list full names."""
    return name.split(' (')[0] if ' (' in name and not name.startswith('(') else name


class LocalSettingsMenu(SettingsMenu):
    TITLES = {**SettingsMenu.TITLES, **{page: name for page, name, _ in BLOCKS if page != 'queue'},
              BLOCK_LIST: OVERFLOW_NAME, 'audio_track': 'Track', 'sub_track': 'Track',
              'device': 'Output device', 'passthrough': 'Passthrough (HDMI)', 'channels': 'Speaker layout',
              'delay': 'Audio delay', 'chapters': 'Chapters', 'sub_mode': 'Subtitle mode',
              'sub_delay': 'Subtitle delay', 'icc': 'Colour profile'}
    # A block's top page has no parent: Back closes it (go_back). The ranges and the colour
    # profile are on the Video page (LocalPlayerWindow.RANGES_PARENT). Playback speed has no
    # page: its inline control is on Video (options() turns the YouTube player's 'speed' into it).
    PARENTS = {**SettingsMenu.PARENTS, 'audio_track': 'audio', 'device': 'audio', 'passthrough': 'audio',
               'channels': 'audio', 'delay': 'audio', 'sub_track': 'subtitles', 'sub_mode': 'subtitles',
               'sub_delay': 'subtitles', 'chapters': 'video',
               'input_range': 'video', 'output_range': 'video', 'icc': 'video'}
    WIDTH = 430
    VALUE_WIDTH = 170
    ALIGN_VALUES = True
    ADVANCED = False   # no Advanced window: every setting has a page here (design 11.1)

    def row_glyph(self, glyph):
        """The page's icon rule (icon_rule): on a 'none' or 'choices' page a row shows no glyph
        (a picked choice still gets its tick); the back row keeps its chevron."""
        if glyph == BACK_GLYPH or icon_rule(self.page) == 'all':
            return glyph
        return None

    def __init__(self, player):
        super().__init__(player)
        self.status_note = None
        self.shown = None           # live_values() of the page as rendered
        self._default_device = None   # (read at, mpv device name); None: read it again
        # The features' pages (local_features.Feature.PAGES/PARENTS), per window.
        self.features = list(getattr(player, 'features', ()))
        self.TITLES = {**self.TITLES, **{k: v for f in self.features for k, v in f.PAGES.items()}}
        self.PARENTS = {**self.PARENTS, **{k: v for f in self.features for k, v in f.PARENTS.items()}}
        self.origin = None          # BLOCK_LIST while the open block was opened from the block list
        self._opened_at = None      # monotonic time a block button last opened or switched the menu
        self._closed_block = None   # the block open when the menu last closed

    # -- the blocks: each opened directly, no main page
    def blocks(self):
        """BLOCKS this window has (Playlist with its feature)."""
        return [block for block in BLOCKS if block[0] in self.TITLES]

    def block_of(self, page):
        """The block `page` belongs to (its top page), or BLOCK_LIST."""
        seen = set()
        while page in self.PARENTS and page not in seen:
            seen.add(page)
            page = self.PARENTS[page]
        return page

    def open_block(self, page, origin=None):
        """Open block `page` directly (its button, the right-click Settings submenu), its
        first row focused; `origin` BLOCK_LIST when the block list opened it."""
        self.origin = origin
        self._opened_at = time.monotonic()
        self.open_page(page)

    def toggle(self):
        """The overflow button: the block list, or closed when open."""
        if self.isVisible():
            self.hide()
        else:
            self.open_block(BLOCK_LIST)

    def main(self):
        """There is no main page: whatever reached it lands on the block list."""
        self.options(BLOCK_LIST)

    def go_back(self):
        """Back (its row, Escape, Left): a child page returns to its owner; a block's top
        page closes the menu, or returns to the block list that opened it."""
        parent = self.PARENTS.get(self.page)
        if parent:
            self.options(parent)
        elif self.page != BLOCK_LIST and self.origin == BLOCK_LIST:
            self.options(BLOCK_LIST)
        else:
            self.hide()

    def picked(self, page):
        """A pick on a shared page returns to its owner."""
        parent = self.PARENTS.get(page)
        self.options(parent, self.TITLES.get(page)) if parent else self.hide()

    def add_settings_menu(self, menu):
        """The right-click menu's Settings submenu: one entry per block, each opening it."""
        sub = menu.addMenu(OVERFLOW_NAME)
        for page, name, _ in self.blocks():
            sub.addAction(name, lambda page=page: self.open_block(page))
        return sub

    def pressed_toggle(self, button, kind):
        """A press on a menu button while the menu is open: the open block's button (and
        the overflow button) closes it, another block's button switches to that block.

        A double-click on a block button opens its block once: a press on the button of
        the block it opened (or switched to) within the double-click interval is that
        double-click's second press, and does nothing. Measured on the hidden desktop: Qt
        delivers it to the popup as a plain press (no double-click event, the first press
        went to the control bar), so only the time tells it apart."""
        block = button.property('block')
        current = self.block_of(self.page)
        if (block == current and self._opened_at is not None
                and time.monotonic() - self._opened_at < QApplication.doubleClickInterval() / 1000):
            return
        if block in (None, BLOCK_LIST) or block == current:
            self.hide()
        else:
            self.open_block(block)

    def closed_by(self, button):
        """The press just after the menu closed is the closing one on the open block's
        button or the overflow button; another block's button opens its block."""
        block = button.property('block')
        return block in (None, BLOCK_LIST) or block == self._closed_block

    def mark_block(self):
        """The open block's button is underlined (ON_STYLE) while its sheet shows."""
        current = self.block_of(self.page) if self.isVisible() else None
        for page, button in getattr(self.player, 'menu_block_buttons', {}).items():
            style = ON_STYLE if page == current else ''
            if button.styleSheet() != style:
                button.setStyleSheet(style)

    def showEvent(self, event):
        super().showEvent(event)
        self.mark_block()

    def hideEvent(self, event):
        self._closed_block = self.block_of(self.page)
        self.origin = None          # the next opening says where it comes from
        super().hideEvent(event)
        self.mark_block()

    def refocus(self, prefix):
        button = row_named(self.page_widgets(QPushButton), prefix)
        if button is not None:
            button.setFocus()
        return button

    def status_text(self):
        for feature in self.features:
            text = feature.status_text(self.page)
            if text is not None:
                return text
        if self.page in DISPLAY_PAGES:
            return super().status_text()
        return 'Now: ' + self.player.audio_status()[1]

    def refresh_status(self):
        """Live audio/display status while such a page is open, and its values
        (what Auto resolved to) when one of them changed."""
        if not self.isVisible():
            return
        if self.status_note is not None:
            self.status_note.setText(self.status_text())
        self.refresh_values()

    def options(self, page, focus=None):
        self.default_device_name(fresh=True)    # a page being built may ask Windows
        speed = page == 'speed'      # the shared presets page: here the inline control on Video
        super().options('video' if speed else page, focus)
        self.shown = self.live_values()
        self.mark_block()
        if speed and self.speed_control is not None:
            self.speed_control.slider.setFocus()

    speed_control = None    # the Video page's Playback speed (local_speed.SpeedControl) while shown

    def reset(self):
        self.speed_control = None
        super().reset()

    def editing(self):
        """Whether a value is being typed in the open page, or a slider's handle or a speed button is held (the
        page is not rebuilt meanwhile)."""
        control = self.speed_control
        if control is not None and control.editing():
            return True
        return any(slider.track is not None and slider.track.isSliderDown() for slider in self.page_widgets(StepSlider))

    def refresh_values(self):
        """Re-render the open page when a value it shows has changed (a file
        loaded, mpv's target or the audio output changed). Compared first, so a
        repeated status call never re-renders: no flicker, no loop."""
        live = self.page in LIVE_PAGES or self.page.startswith('queue')   # also the Playlist's folder pages
        if not live or self.shown is None or self.body is None or self.editing():
            return
        values = self.live_values()
        if values == self.shown:
            return
        focus = self._focused_title()
        scroll = self.scroll.verticalScrollBar().value()
        self.options(self.page)
        # The new body has no scroll range until it is laid out: lay it out now,
        # then restore the position and keep the refocused row in view.
        self.layout().activate()
        self.body.adjustSize()
        self.scroll.verticalScrollBar().setValue(scroll)
        button = self._row_titled(focus) if focus else None
        if button is not None:
            button.setFocus()
            self.scroll.reveal(button)

    def _focused_title(self):
        """The title of the focused row (values change, titles stay)."""
        widget = self.focusWidget()
        if widget is None or widget not in self.page_widgets():
            return None
        return widget.property('title')     # a row's, or an inline control's (the speed slider)

    def _row_titled(self, title):
        return next((b for b in self.page_widgets()
                     if b.property('title') == title and b.isEnabled()), None)

    def live_values(self):
        """Everything a live page shows that mpv or Windows can change by itself."""
        p = self.player
        values = [tuple(value for _, value, _, _ in self.main_rows()),
                  tuple(value for _, value, _, _ in self.video_rows()),
                  # Only on the pages that show it: on Vulkan the delay follows the speed, set on the Video page.
                  (p.audio_delay(), p.device_audio_delay(), getattr(p, 'output_path', ''))
                  if self.page in ('audio', 'delay') else (),
                  p.audio_status(), display_menu.live_values(p), self.icc_value(), self.sub_white_value(),
                  self.device_value(), self.default_device_name(), self.channels_value(), self.release_value(),
                  self.subtitle_mode_value(), p.encode_status()]
        values += [feature.live_value() for feature in self.features if hasattr(feature, 'live_value')]
        return tuple(values)

    # -- what Auto and the defaults resolve to (design 10 R1/R2), from mpv and Windows;
    # the HDR output values are display_menu's (SettingsMenu.curve_value and the rest)
    def default_device_name(self, fresh=False):
        """The Windows default output's name in mpv's device list (what 'auto'
        opens), or None. Windows is asked again only after audio_changed() (mpv
        reported another device list or output) or, `fresh` (a page is being
        built), when the last answer is older than DEFAULT_DEVICE_SECONDS; a
        live re-check while a page is open never asks Windows by itself."""
        from . import local_audio_extras
        import time
        now = time.monotonic()
        cached = self._default_device
        if cached is None or (fresh and now - cached[0] > DEFAULT_DEVICE_SECONDS):
            cached = self._default_device = (now, local_audio_extras.default_output_device())
        device = cached[1]
        names = dict(self.player.audio_devices())
        return names.get(device) if device and device != 'auto' else None

    def audio_changed(self):
        """mpv's device list, output or output format changed: the Windows default may have too."""
        self._default_device = None

    def device_value(self, fresh=False):
        """'Default · HDMI TV' (the device 'auto' opens), or the chosen device."""
        p = self.player
        setup = p.audio_setup()
        if setup.device in ('', 'auto'):
            name = self.default_device_name(fresh)
            return f'Default · {device_short(name)}' if name else 'Default'
        return device_short(dict(p.audio_devices()).get(setup.device, setup.device))

    def channels_value(self):
        """'Windows · 5.1': the layout mpv sends (audio-out-params) on the output
        open now (PlayerWindow.audio_output_state); while bitstreaming the receiver
        decodes, so no layout applies; while encoding, the Dolby Digital layout (at
        most 5.1, whatever is chosen: the layout only reaches PCM, i.e. stereo and
        mono sources); 'Windows · …' while the output opens."""
        p = self.player
        setup = p.audio_setup()
        name = CHANNELS_SHORT.get(setup.channels, setup.channels)
        if not p.loaded or not p.current_audio_track():
            return name
        state = p.audio_output_state()
        if state.get('no_sound'):
            from .local_tone import not_used
            return not_used('no sound')
        out = state['audio-out-params']
        if p.audio_status()[0] == ENCODE_NAME:
            return f"{ENCODE_NAME} {encoded_layout(state['audio-params'], state['track'])}"
        if is_bitstreaming(out):
            return RECEIVER_DECODES
        layout = output_layout(out)
        if not layout:
            return f'{name} · …' if setup.channels in ('auto-safe', 'auto') and state['switching'] else name
        same = layout == name or (layout, name) == ('2.0', 'Stereo')
        return name if same else f'{name} · {layout}'

    def release_value(self):
        """Release when paused; nothing to release while the device is shared (R2)."""
        p = self.player
        extras = p.audio_extras
        if extras is None:
            return ''
        from .local_tone import not_used
        shared = extras.setup.release_after and not p.audio_setup().exclusive_mode
        return not_used('shared mode') if shared else RELEASE_AFTER[extras.setup.release_after]

    def subtitle_outcome(self):
        """What the subtitle mode did for the open file (PlayerWindow.subtitle_outcome,
        recorded when it ran): 'English', 'English · Forced', 'off for this
        video', 'no subtitles', 'resumed', 'kept your choice', 'your choice';
        'next file' when the mode was changed since; '' before it ran."""
        p = self.player
        mode, outcome = getattr(p, 'subtitle_outcome', None) or (None, None)
        if not p.loaded or outcome is None:
            return ''
        if mode != p.subtitle_mode:
            return 'next file'
        if isinstance(outcome, str):
            return outcome
        track = next((t for t in getattr(p, 'media_tracks', []) if t.get('type') == 'sub' and t.get('id') == outcome),
                     {})
        code = str(track.get('lang') or '')
        name = language_name(code) if code and language(code) not in ('', 'und', 'mis', 'zxx', 'mul') else ''
        name = name or f'Track {outcome}'
        return f'{name} · Forced' if track.get('forced') else name

    def subtitle_mode_value(self):
        """'Auto · English', 'Auto · kept your choice', 'Always · next file' (design 10 R1)."""
        p = self.player
        name = SUBTITLE_MODES.get(p.subtitle_mode, 'Auto')
        outcome = self.subtitle_outcome() if p.subtitle_mode != 'off' else ''
        return f'{name} · {outcome}' if outcome else name

    # -- the block list
    def anchored_rows(self):
        """The features' rows by anchor (local_features.ANCHORS)."""
        anchored = {}
        for feature in self.features:
            for anchor, row in feature.main_rows():
                # An unknown anchor still shows its row (before Post-processing).
                anchored.setdefault(anchor if anchor in ANCHORS else 'before:post', []).append(row)
        return anchored

    def video_rows(self, anchored=None):
        """The Video page (design 11.1): Chapters when the file has them, the disc's
        Edition and Title, Picture size, Refresh rate, Input range, Output range,
        Colour profile, Seek-bar thumbnails, Screenshots (VIDEO_ORDER), then any
        other feature row anchored 'video'."""
        p = self.player
        rows = []
        chapters = p.chapter_menu()
        if chapters:
            current = next((i for i, c in enumerate(chapters) if c['selected']), None)
            rows.append(('Chapters', f'{current + 1}/{len(chapters)}' if current is not None else str(len(chapters)),
                         'bookmark-multiple-outline', 'chapters'))
        rows += (self.anchored_rows() if anchored is None else anchored).get('video', [])
        # The ranges and the colour profile belong to the picture, not to HDR;
        # the range pages are display_menu's, with Back to Video.
        rows += [('Input range', display_menu.input_range_value(p), 'import', 'input_range'),
                 ('Output range', display_menu.output_range_value(p), 'export', 'output_range'),
                 ('Colour profile', self.icc_value(), 'palette-outline', 'icc')]
        order = {page: index for index, page in enumerate(VIDEO_ORDER)}
        return sorted(rows, key=lambda row: order.get(row[3], len(order)))   # stable: feature order after

    def main_rows(self):
        """The block list (BLOCK_LIST, the overflow button's page) with each block's value: the
        blocks in BLOCKS order, and features' rows at their anchors."""
        p = self.player
        anchored = self.anchored_rows()
        rows = [('Audio', self.audio_track_value(), 'music-note-outline', 'audio'),
                ('Subtitles', p.subtitle_value(), 'subtitles-outline', 'subtitles')]
        rows += anchored.get('after:subtitles', [])
        rows += anchored.get('after:speed', [])     # the Playlist (local_queue)
        rows += anchored.get('after:output', [])
        # Chapters, the disc's rows, Picture size and Refresh rate are on the
        # Video page (design 11.1); the anchor stays for other features' rows.
        rows += anchored.get('after:chapters', [])
        # Its value: the picture size while a file plays (short; the page has the rest).
        view = next((value for _, value, _, page in self.video_rows(anchored) if page == 'view'), '')
        rows.append(('Video', view, 'video-outline', 'video'))
        rows += anchored.get('before:display', [])
        rows.append(('HDR', *display_menu.main_row(p)[1:]))     # the YouTube player's HDR output
        rows += anchored.get('after:display', [])
        rows += anchored.get('before:post', [])
        rows.append(('Post-processing', p.picture_summary(), 'auto-fix', 'post'))
        return rows

    def audio_track_value(self):
        """The Audio ▸ Track row: the playing track, or None."""
        p = self.player
        audio = p.current_audio_track()
        return p.short_track_name(audio) if audio else 'None'

    # -- pages
    def fill(self, page):
        """Feature pages first (local_features.Feature.fill), then the window's."""
        if any(feature.fill(self, page) for feature in self.features):
            return
        p = self.player
        if page == BLOCK_LIST:
            # Playback info is the control bar's button (and I), not a row here.
            self.origin = BLOCK_LIST
            for name, value, glyph, target in self.main_rows():
                self.main_row(name, value, glyph, target)
        elif page in AUDIO_PAGES:
            self.fill_audio(page)
        elif page in SUBTITLE_PAGES:
            self.fill_subtitles(page)
        elif page == 'video':
            # Playback speed first: an inline control, not a row (design 11.24).
            self.speed_control = SpeedControl(p.speed, self.k, icon('play-speed'))
            self.add_to_page(self.speed_control)
            self.speed_control.show()
            for name, value, glyph, target in self.video_rows():
                self.row(name, value, glyph, lambda _=False, target=target: self.options(target), arrow=True)
        elif page == 'chapters':
            for chapter in p.chapter_menu():
                self.row(chapter['title'], clock_text(chapter['start']), checked=chapter['selected'],
                         callback=lambda _=False, c=chapter: (p.select_chapter(c['index']), self.hide()))
        elif page == 'icc':
            self.fill_icc(page)
        else:
            super().fill(page)     # also the HDR output pages (display_menu)
            if page == 'display':
                for feature in self.features:     # local_hdr: Windows HDR for HDR video
                    feature.display_rows(self)

    def _back_to(self, page, focus, callback):
        """A track pick: ``callback``, then back to its block's ``page`` on the ``focus`` row."""
        def run(_=False):
            callback()
            self.options(page, focus)
        return run

    def fill_subtitles(self, page):
        """Subtitle tracks, second subtitles, size and position (local_view), Load
        subtitles… and the subtitle mode."""
        p = self.player
        view = next((f for f in self.features if isinstance(f, ViewFeature)), None)
        if page == 'sub_track':
            for track in p.subtitle_menu_tracks():
                # select_subtitle lets local_view swap a track that is the second subtitles.
                self.row(track['name'], checked=track['selected'],
                         callback=self._back_to('subtitles', 'Track', lambda t=track: p.select_subtitle(t['id'])))
        elif page == 'subtitles':
            # Off and the tracks are a page of their own, so the rows below keep their place.
            # The block's own glyph, as Audio's Track row has Audio's: closed-caption is the captions button's.
            self.row('Track', p.subtitle_value(), 'subtitles-outline', lambda: self.options('sub_track'),
                     arrow=True)
            if view is not None:
                view.subtitle_rows(self)
            self.subtitle_delay_row()     # Z / X; the YouTube player's Subtitles page has it too
            self.row('Subtitle mode', self.subtitle_mode_value(), 'translate',
                     lambda: self.options('sub_mode'), arrow=True)
            self.sub_hdr_slider()
            self.row('Load subtitles…', glyph='folder-open-outline', callback=lambda: (self.hide(), p.open_subtitle()),
                     opens='dialog')
        elif page == 'sub_delay':
            self.fill_sub_delay(page)
        elif page == 'sub_mode':
            self.note('Which subtitles start automatically. Auto: forced subtitles, or full subtitles '
                      'when the audio is not in your language.'
                      + (' A new mode applies from the next file; Off also turns them off now.'
                         if p.loaded else ''))
            outcome = self.subtitle_outcome()
            for mode, name in SUBTITLE_MODES.items():
                # The chosen mode says what it did for the open file (recorded when it ran).
                self.row(name, outcome if p.subtitle_mode == mode and mode != 'off' else '',
                         checked=p.subtitle_mode == mode,
                         callback=lambda _=False, mode=mode: (p.set_subtitle_mode(mode), self.options('subtitles')))

    def sub_hdr_slider(self):
        """Brightness in HDR on the Subtitles page: how bright text subtitles are on an HDR output
        (display_output.sub_white), a slider from the Windows SDR white up; a pick stays on the page."""
        p = self.player
        setup, info = p.display_setup(), p.display_info()
        windows = info.sdr_white_nits if info is not None else None
        windows = f'{windows:.0f} nits' if isinstance(windows, (int, float)) and windows > 0 else ''
        kept = setup.sub_white if setup.sub_white and setup.sub_white not in SUB_WHITES else None
        steps = [{'label': 'Windows', 'title': 'Windows SDR white', 'checked': not setup.sub_white, 'enabled': True,
                  'tip': windows, 'change': 0}]
        steps += [{'label': str(nits), 'title': f'{nits} nits', 'checked': setup.sub_white == nits, 'enabled': True,
                   'tip': 'Default' if nits == DEFAULT_SUB_WHITE else 'Custom' if nits == kept else '', 'change': nits}
                  for nits in sorted({*SUB_WHITES, *((kept,) if kept else ())})]
        tip = ('How bright the white of text subtitles is in HDR video on an HDR output. 203 nits is the reference '
               "white of HDR video; Windows uses the SDR content brightness from Windows' HDR settings. In SDR video "
               "subtitles follow the video's own white. Image subtitles (PGS on a disc) keep the brightness they "
               'were made with.')
        self.step_slider({'title': 'Brightness in HDR', 'value': self.sub_white_value(), 'glyph': 'brightness-5',
                          'tip': tip, 'steps': steps},
                         lambda step: (p.set_display_setup(sub_white=step['change']),
                                       self.options('subtitles', 'Brightness in HDR')))

    def fill_icc(self, page):
        """Colour profile: Auto (the Windows SDR display profile), Off, or a chosen
        file; SDR output only (display_output.icc_plan)."""
        from .local_tone import not_used
        p = self.player
        setup, display = p.display_setup(), p.display
        info = display.info
        self.note('Corrects colours on a calibrated SDR display from its ICC profile. Auto uses the profile '
                  'Windows has for this display. Only for SDR output: HDR output, and SDR with Windows\' '
                  'automatic colour management, use Windows\' own calibration (MHC2) instead.')
        plan = display.icc_plan()
        if plan.reason and plan.mode != 'off':
            self.note(f'{not_used(plan.reason)}.', 'muted')
        name = info.sdr_profile_name if info is not None and info.sdr_profile_name else 'no Windows profile'

        def pick(mode, focus):
            return self._stay(page, lambda: p.set_display_setup(icc_mode=mode), focus)
        self.row('Auto', name, checked=setup.icc_mode == 'auto', callback=pick('auto', 'Auto'))
        self.row('Off', checked=setup.icc_mode == 'off', callback=pick('off', 'Off'))
        if setup.icc_file:
            self.row('Profile file', Path(setup.icc_file).name, checked=setup.icc_mode == 'file',
                     callback=pick('file', 'Profile file')).setToolTip(setup.icc_file)
        self.row('Choose file…', glyph='folder-open-outline',
                 callback=lambda: (self.hide(), p.choose_icc_profile()), opens='dialog')

    # -- the Local Player's own display values (Video ▸ Colour profile, Subtitles ▸ Brightness in HDR)
    def icc_value(self):
        """The Colour profile row: 'Auto · <Windows profile>', the chosen file's name
        (once mpv reads the path back), 'Off', or 'Not used · HDR output' and the
        other reasons of display_output.icc_plan."""
        from .local_tone import not_used
        display = self.player.display
        plan = display.icc_plan()
        if plan.mode == 'off':
            return 'Off'
        if plan.reason:
            return not_used(plan.reason)
        if plan.auto:
            # Applied only once mpv reads it back (None: not reported yet).
            name = display.info.sdr_profile_name if display.info is not None else ''
            return f'Auto · {name}' if display.readback.get('icc-profile-auto') is True else 'Auto · …'
        name = Path(plan.path).name
        return name if same_path(display.readback.get('icc-profile'), plan.path) else f'{name} · …'

    def sub_white_value(self):
        """The subtitles' white on an HDR output (sub-hdr-peak as mpv reads it back):
        '203 nits', 'Windows · 160 nits'; 'Not used · SDR output'; over SDR video
        they follow the video's white: 'Not used · SDR video'."""
        from .local_tone import not_used
        p = self.player
        setup, info = p.display_setup(), p.display_info()
        if self.output_hdr() is False:
            return not_used('SDR output')
        display = p.display
        if p.loaded and display.source() == 'sdr':
            return not_used('SDR video')
        # mpv names 203 'sdr', and 'auto' takes hdr-reference-white: the Windows white.
        back = display.readback.get('sub-hdr-peak')
        back = DEFAULT_SUB_WHITE if back == 'sdr' else back
        if back == 'auto':
            return 'Windows'
        nits = back if isinstance(back, (int, float)) and not isinstance(back, bool) else sub_white(setup, info)
        if not setup.sub_white:
            return f'Windows · {nits:g} nits' if nits else 'Windows'
        return f'{nits:g} nits' if nits else f'{setup.sub_white} nits'

    def fill_audio(self, page):
        """Audio tracks and the audio output pages (device, passthrough, speakers, delay)."""
        p = self.player
        if page == 'audio_track':
            tracks = p.audio_menu_tracks()
            for track in tracks:
                self.row(track['name'], checked=track['selected'],
                         callback=self._back_to('audio', 'Track', lambda t=track: p.select_audio(t['id'])))
            if not tracks:
                self.row('No audio tracks').setEnabled(False)
        elif page == 'audio':
            # The sound (track, night mode, volume), then the output device.
            setup = p.audio_setup()
            self.status_note = self.note('Now: ' + p.audio_status()[1])
            self.row('Track', self.audio_track_value(), 'music-note-outline', lambda: self.options('audio_track'),
                     arrow=True)
            extras = p.audio_extras
            if extras is not None:
                self.row('Night mode', extras.night_value(), 'weather-night',
                         lambda: self.options('night'), arrow=True).setToolTip(extras.night_value())
            for feature in self.features:     # local_volume: Maximum volume, ReplayGain
                feature.audio_rows(self)
            if setup.device in ('', 'auto'):
                default = self.default_device_name()
                device = f'System default · {default}' if default else 'System default'
            else:
                device = dict(p.audio_devices()).get(setup.device, setup.device)
            self.row('Output device', self.device_value(), 'speaker', lambda: self.options('device'),
                     arrow=True).setToolTip(device)
            self.row('Passthrough (HDMI)', passthrough_value(setup.passthrough), 'surround-sound',
                     lambda: self.options('passthrough'), arrow=True)
            self.row('Speaker layout', self.channels_value(), 'speaker-wireless',
                     lambda: self.options('channels'), arrow=True)
            self.toggle_row('Encode to Dolby Digital', p.encode_status(), setup.encode_ac3,
                            self._stay(page, lambda: p.set_audio_setup(encode_ac3=not setup.encode_ac3),
                                       'Encode to Dolby Digital'), glyph='dolby').setToolTip(
                'Sends sources with more than two channels as Dolby Digital 5.1 (640 kb/s), for a TV that '
                'mishandles multichannel PCM. Stereo stays PCM; passthrough formats are sent untouched. '
                'Uses exclusive mode.')
            forced = setup.exclusive_reason
            row = self.toggle_row('Exclusive mode', 'Required' if forced else '', setup.exclusive_mode,
                                  self._stay(page, lambda: p.set_audio_setup(exclusive=not setup.exclusive),
                                             'Exclusive mode'),
                                  enabled=not forced, glyph='lock-outline')
            if forced:
                row.setToolTip(f'Required by the {forced}: other apps are silent while the player plays.')
            self.row('Audio delay', delay_text(p.audio_delay()), 'timer-outline',
                     lambda: self.options('delay'), arrow=True)
            extras = p.audio_extras
            if extras is not None:  # the WP-B feature's pages
                self.row('Keep receiver awake', extras.receiver_value(), 'amplifier',
                         lambda: self.options('receiver'), arrow=True)
                self.row('Release when paused', self.release_value(), 'pause-circle-outline',
                         lambda: self.options('release'), arrow=True)
            self.row('Restart audio output', glyph='refresh',
                     callback=self._stay(page, p.apply_audio, 'Restart audio output'))
        elif page == 'device':
            setup = p.audio_setup()
            default = self.default_device_name()
            for name, label in p.audio_devices():
                # The default row names the device Windows uses as default (mpv's 'auto').
                self.row(label, device_short(default) if name == 'auto' and default else '',
                         checked=name == setup.device,
                         callback=lambda _=False, name=name: (p.set_audio_setup(device=name),
                                                              self.options('audio', 'Output device')))
        elif page == 'passthrough':
            self.note('Sends these formats untouched to a receiver or TV that decodes them. Uses exclusive '
                      'mode, so other apps are silent while the player plays.')
            setup = p.audio_setup()
            for code, name in PASSTHROUGH.items():
                on = code in setup.passthrough
                self.toggle_row(name, '', on,
                                self._stay(page, lambda code=code, on=on: p.set_passthrough(code, not on), name))
            self.status_note = self.note('Now: ' + p.audio_status()[1])
        elif page == 'channels':
            self.note('The speaker layout decoded audio is mixed to. Windows mixes shared audio to its own '
                      'speaker setup, so 5.1, 7.1 and Everything use exclusive mode (other apps are silent '
                      'while the player plays). Passthrough formats are not affected.')
            setup = p.audio_setup()
            if setup.encode_ac3:
                self.note('Dolby Digital encoding is on: sources with more than two channels go out as Dolby '
                          'Digital (at most 5.1) whatever is chosen here; this layout applies to stereo and mono.')
            value = self.channels_value()
            now = value if value == RECEIVER_DECODES or value.startswith(ENCODE_NAME) else value.partition(' · ')[2]
            for value, name in CHANNELS.items():
                # The chosen row carries what it gives now ('5.1', 'TV or receiver decodes').
                self.row(name, now if setup.channels == value else '', checked=setup.channels == value,
                         callback=lambda _=False, value=value: (p.set_audio_setup(channels=value),
                                                                self.options('audio', 'Speaker layout')))
        elif page == 'delay':
            self.note(f'{delay_text(p.audio_delay())} in total. Positive values play the sound later (use '
                      'when the picture lags behind, for example on a TV with processing). The output delay is kept '
                      'separately for PCM, Dolby Digital encoding and each passthrough format, and follows '
                      'the one playing.')
            path = OUTPUT_PATHS.get(getattr(p, 'output_path', ''), '')
            # The last path's delay until the output open now is that path: without a file (the next file
            # starts with it), with no output, while it opens, for a track with no sound at this point; after
            # another device was chosen, that device's delay for the path, named as the Output device row does.
            if p.current_output_path():
                title = 'This output'
            else:
                title = 'Last output' if p.path_on_chosen_device() else self.device_value()
            self.section(f"{title}{' · ' + path if path else ''} · "
                         f"{delay_text(p.device_audio_delay())}")
            for ms in (-50, -10, 10, 50):
                label = f'{ms:+d} ms'.replace('-', '−')
                self.row(label, callback=self._stay(page, lambda ms=ms: p.nudge_device_delay(ms), label))
            self.row('Reset', callback=self._stay(page, lambda: p.set_audio_delay(0), 'Reset'))
            if p.local_path:
                # Rows named "File …" so a click keeps the focus in this section.
                keys = ' / '.join(k for k in (p.key_text('audio_earlier'), p.key_text('audio_later')) if k)
                self.section(f'This file · {delay_text(p.file_audio_offset())}'
                             + (f" · {keys.replace('-', '−')}" if keys else ''))
                for ms in (-50, -10, 10, 50):
                    label = f'{ms:+d} ms'.replace('-', '−')
                    self.row(label, callback=self._stay(page, lambda ms=ms: p.nudge_audio_delay(ms),
                                                        f'File {label}')).setAccessibleName(f'File {label}')
                self.row('Reset', callback=self._stay(page, lambda: p.set_file_audio_delay(0), 'File reset')
                         ).setAccessibleName('File reset')
            lag = p.motion_lag() if hasattr(p, 'motion_lag') else 0
            if lag:      # the rest of the total: Motion's own delay while it runs
                self.section(f'Motion · {delay_text(lag)}, keeps the sound with the picture')
            screen = p.screen_lag() if hasattr(p, 'screen_lag') else 0
            if screen:   # and the time a picture waits to be shown (Vulkan: display sync, or the display's rate)
                self.section(f'Display · {delay_text(screen)}, keeps the sound with the picture')
