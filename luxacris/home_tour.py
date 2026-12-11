# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The first-run tour: a few cards on the home page, from the first launch until Done or Hide the tour
(docs/local-player-design.md 11.36; its texts: docs/dev/names.md)."""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from . import design_tokens as T
from .player_ui import RingButton, time_font

DONE_SETTING = 'home/tour_done'
# (title, text): {action} is ' (<its key>)' while that action has a key (local_keys), else nothing
STEPS = (
    ('Open a video',
     'Open file…, Open folder… or Open URL… above, or drop a file, a folder or a playlist on the window. '
     'A file brings the other videos of its folder as the playlist.'),
    ('The menus',
     'Seven buttons on the console open the menus: Audio, Subtitles, Playlist, Video, HDR, Post-processing and '
     'Processed copy. '
     'Right-click → Settings opens them too, here as well.'),
    ('The picture',
     'Post-processing lists the picture steps in the order they run. For your own files the defaults keep the '
     'picture as mastered, and a step that cannot run says why. Compare original{compare} shows the original '
     'at once.'),
    ('What is playing, and how',
     'Playback info{info} shows the file and the path its picture and sound take, step by step.'),
    ('Help',
     'The User guide{user_guide}, also in the right-click menu, explains every menu and key; About… there '
     'shows the version and the licences.'),
)
BACK, NEXT, DONE, HIDE = 'Back', 'Next', 'Done', 'Hide the tour'


def step_text(text, key_text):
    """`text` with each {action} as ' (<key>)', or nothing for an action without a key."""
    keys = {action: (f' ({key_text(action)})' if key_text(action) else '') for action in ('compare', 'info', 'user_guide')}
    return text.format(**keys)


def done(settings):
    """Put away for good; also without settings (a page built without a player: no tour)."""
    return settings is None or settings.value(DONE_SETTING, False) in (True, 'true')


def keyboard_reason(button):
    """The focus reason that keeps a moved focus as it came: the ring for the keyboard, none after a click."""
    keyboard = getattr(button, 'ring_shown', lambda: False)()
    return Qt.FocusReason.TabFocusReason if keyboard else Qt.FocusReason.MouseFocusReason


class HomeTour(QWidget):
    """The cards, one at a time: its title, its text, `n of N`, Back, Next (Done on the last) and Hide the tour.
    Done and Hide the tour put it away for good (DONE_SETTING) and emit `finished`."""
    finished = Signal()

    def __init__(self, key_text, parent=None):
        super().__init__(parent)
        self.key_text = key_text
        self.index = 0
        self.setObjectName('homeTour')
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setStyleSheet(f'QWidget#homeTour {{ background: {T.SURFACE_RAISED}; border-radius: 8px; }}')
        self.setAccessibleName('Tour')
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 12)
        layout.setSpacing(0)
        self.title = QLabel()
        self.title.setStyleSheet(f'color: {T.TEXT_PRIMARY}; font-size: {T.TYPE_BODY_STRONG[0]}px; '
                                 f'font-weight: {T.TYPE_BODY_STRONG[1]};')
        layout.addWidget(self.title)
        layout.addSpacing(6)
        self.text = QLabel()
        self.text.setWordWrap(True)
        self.text.setStyleSheet(f'color: {T.TEXT_SECONDARY}; font-size: {T.TYPE_BODY[0]}px;')
        layout.addWidget(self.text)
        layout.addSpacing(10)
        row = QHBoxLayout()
        layout.addLayout(row)
        row.setSpacing(10 - 2 * RingButton.MARGIN)
        row.setContentsMargins(-RingButton.MARGIN, 0, -RingButton.MARGIN, 0)
        self.count = QLabel()
        self.count.setFont(time_font(T.TYPE_CAPTION[0]))
        self.count.setStyleSheet(f'color: {T.TEXT_SECONDARY}; font-size: {T.TYPE_CAPTION[0]}px;')
        quiet = (f'background: transparent; color: {T.TEXT_PRIMARY}; font-size: {T.TYPE_BODY[0]}px; '
                 f'padding: 6px 12px; border: none; outline: none;')
        self.back = RingButton(BACK, quiet, radius=6, hover=f'background: {T.SURFACE_HOVER};')
        self.next = RingButton(NEXT, f'background: {T.ACCENT}; color: {T.TEXT_ON_ACCENT}; '
                               f'font-size: {T.TYPE_BODY_STRONG[0]}px; font-weight: {T.TYPE_BODY_STRONG[1]}; '
                               'padding: 6px 16px; border: none; outline: none;', radius=6,
                               hover=f'background: {T.ACCENT_HOVER};', pressed=f'background: {T.ACCENT_PRESSED};')
        self.hide_button = RingButton(HIDE, quiet.replace(T.TEXT_PRIMARY, T.TEXT_SECONDARY), radius=6,
                                      hover=f'background: {T.SURFACE_HOVER};')
        self.back.clicked.connect(lambda: self.show_step(self.index - 1))
        self.next.clicked.connect(self._next)
        self.hide_button.clicked.connect(self.finished.emit)
        row.addWidget(self.count)
        row.addStretch()
        for button in (self.hide_button, self.back, self.next):
            row.addWidget(button)
        self.show_step(0)

    def show_step(self, index):
        self.index = max(0, min(index, len(STEPS) - 1))
        title, text = STEPS[self.index]
        self.title.setText(title)
        self.text.setText(step_text(text, self.key_text))
        self.count.setText(f'{self.index + 1} of {len(STEPS)}')
        last = self.index == len(STEPS) - 1
        self.next.setText(DONE if last else NEXT)
        focused = self.window().focusWidget()       # the window's focus child, also while it is not active
        going = [b for b, shown in ((self.back, self.index > 0), (self.hide_button, not last)) if not shown]
        if focused in going:
            self.next.setFocus(keyboard_reason(focused))    # the keyboard stays in the tour, before the button goes
        self.back.setVisible(self.index > 0)
        self.hide_button.setVisible(not last)

    def keys_changed(self):
        self.show_step(self.index)

    def height_for(self, width):
        """The tallest card's height at `width`: the card keeps one height, so nothing jumps between cards."""
        at, tallest = self.index, 0
        for index in range(len(STEPS)):
            self.show_step(index)
            tallest = max(tallest, self.layout().totalHeightForWidth(width))
        self.show_step(at)
        return tallest

    def _next(self):
        if self.index == len(STEPS) - 1:
            self.finished.emit()
        else:
            self.show_step(self.index + 1)
