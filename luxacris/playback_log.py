# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The Playback log window (both players): mpv's warnings and errors and the player's own
lines (`Player: …`) of this session, live while it is open, with Copy, Save… and Open log
folder (the persistent log, luxacris.player_log).

The window keeps what came since the player started, across files (a heading line names each
file opened), up to LINES lines; mpv's own last lines (MpvBackend.last_log) still serve the
error messages. A line that comes again right after itself is kept once, with its count
(`… (443 times)`): a file can make mpv or FFmpeg say the same thing for every frame. Lines that
come while it is open are added together every FLUSH_MS. Esc closes it, as it closes a dialog. Copy and
Save write the lines scrubbed as the persistent log is (player_log.scrub: web addresses become
`<url>` or the YouTube id, the user's profile folder `%USERPROFILE%`; local file names stay).
Tests replace set_clipboard,
PlaybackLog.ask_path, PlaybackLog.come_forward and player_log.open_folder (tests/conftest.py):
none of them may touch the user's clipboard, open a dialog or bring a window to the front.
"""
from collections import deque
from datetime import datetime
from pathlib import Path
import re

from PySide6.QtCore import QStandardPaths, Qt, QTimer
from PySide6.QtGui import QGuiApplication, QTextCursor
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

from . import design_tokens as T
from . import player_log
from .player_ui import time_font

TITLE = 'Playback log'
LINES = 5000
FLUSH_MS = 75           # appends while open are coalesced: one costs about 0.15 ms a line
EMPTY = "Nothing logged yet. mpv's warnings and the player's own lines appear here as they happen."


def default_name(now=None):
    """'Playback log 2026-10-16 21-04.txt' (Save…'s suggestion, in Documents)."""
    return f"Playback log {(now or datetime.now()).strftime('%Y-%m-%d %H-%M')}.txt"


def counted(line, count):
    """A line as the log keeps it after it came `count` times in a row: 'line (443 times)'."""
    return line if count < 2 else f'{line} ({count} times)'


# A line as counted() writes it: the line, the count. A line that came with that ending of its own reads as
# counted too: Copy and Save then show only that fixed ending unscrubbed.
COUNTED = re.compile(r'(.*) \((\d+) times\)')


def times(line):
    """How often a line of the log came: its count, 1 for a line without one."""
    match = COUNTED.fullmatch(line)
    return int(match[2]) if match else 1


def set_clipboard(text):
    QGuiApplication.clipboard().setText(text)


class LogView(QPlainTextEdit):
    """Ctrl+wheel changes the log's text by two pixels per notch (the style sets its size in pixels, which
    Qt's own zoom, in points, does not follow)."""
    def __init__(self):
        super().__init__()
        self._wheel_remainder = 0

    def wheelEvent(self, event):
        if not event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            super().wheelEvent(event)
            return
        movement = event.angleDelta().y()
        if movement * self._wheel_remainder < 0:
            self._wheel_remainder = 0
        delta = self._wheel_remainder + movement
        steps = int(delta / 120)
        self._wheel_remainder = delta - steps * 120
        font = self.document().defaultFont()
        target = max(10, min(32, font.pixelSize() + 2 * steps))
        if target != font.pixelSize():
            font.setPixelSize(target)
            self.document().setDefaultFont(font)
        event.accept()


class PlaybackLog(QWidget):
    """A window of its own, owned by the player (it stays above it)."""

    def __init__(self, player):
        super().__init__(player, Qt.WindowType.Window)
        self.setObjectName('playbackLog')
        self.setWindowTitle(TITLE)
        self.resize(850, 450)
        self.journal = player.journal if player is not None else None
        self.lines = deque(maxlen=LINES)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)
        self.view = LogView()
        self.view.setFont(time_font())
        self.view.setReadOnly(True)
        self.view.setMaximumBlockCount(LINES)
        self.view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.view.setPlaceholderText(EMPTY)
        layout.addWidget(self.view, 1)
        row = QHBoxLayout()
        layout.addLayout(row)
        self.status = QLabel('')
        self.status.setStyleSheet(f'color: {T.TEXT_SECONDARY};')
        row.addWidget(self.status, 1)
        self.folder_button = QPushButton('Open log folder')
        self.folder_button.setToolTip("The player's log files, kept across sessions")
        self.folder_button.clicked.connect(self.open_folder)
        self.save_button = QPushButton('Save…')
        self.save_button.setToolTip('Save these lines as a text file')
        self.save_button.clicked.connect(self.save)
        self.copy_button = QPushButton('Copy')
        self.copy_button.setToolTip('Copy these lines')
        self.copy_button.clicked.connect(self.copy)
        for button in (self.folder_button, self.save_button, self.copy_button):
            row.addWidget(button)
        self.pending = []            # lines that came while open, not yet in the view
        self.last, self.count = None, 0      # the last line as it came, and how often in a row
        self.recount = None          # the view's last line as it reads now (its count rose), not yet shown
        self.flush_timer = QTimer(self)
        self.flush_timer.setSingleShot(True)
        self.flush_timer.setInterval(FLUSH_MS)
        self.flush_timer.timeout.connect(self.flush)

    # ---------------------------------------------------------------- the lines
    def add(self, message, *, hidden=player_log.HIDDEN):
        """Lines that just came (mpv's output or a player's note): shown at once while open. A line that
        comes again right after itself is not added again: the last line counts it (`counted`)."""
        if self.journal is not None:
            message = self.journal.text(message, hidden)
        lines = [line for line in str(message).splitlines() if line.strip()]
        if not lines:
            return
        visible = self.isVisible()
        for line in lines:
            if self.lines and line == self.last:
                self.count += 1
                self.lines[-1] = counted(line, self.count)
                if visible and self.pending:
                    self.pending[-1] = self.lines[-1]       # not in the view yet
                elif visible:
                    self.recount = self.lines[-1]           # in the view: rewritten at the next flush
                continue
            self.last, self.count = line, 1
            self.lines.append(line)
            if visible:
                self.pending.append(line)
        if visible and not self.flush_timer.isActive():
            self.flush_timer.start()

    def flush(self):
        """The lines that came since the last flush, into the view. At the end the view follows;
        further up it stays on the same lines, also when the cap trims the oldest ones."""
        self.flush_timer.stop()
        lines, self.pending = self.pending, []
        recount, self.recount = self.recount, None
        if not (lines or recount) or not self.isVisible():
            return
        bar = self.view.verticalScrollBar()
        following = bar.value() >= bar.maximum() - 2
        kept, before = bar.value(), self.view.document().blockCount()
        if recount is not None:     # the last line shown came again: its count, in place
            cursor = QTextCursor(self.view.document().lastBlock())
            cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
            cursor.insertText(recount)
        if lines:
            self.view.appendPlainText('\n'.join(lines))
        trimmed = max(0, before + len(lines) - self.view.document().blockCount())
        bar.setValue(bar.maximum() if following else max(0, kept - trimmed))

    def heading(self, name):
        """A file is opened: its name heads the lines that follow."""
        self.add(f'── {name} ──', hidden='── YouTube video <hidden> ──')

    def text(self):
        return '\n'.join(self.lines)

    def shared_text(self):
        """What Copy and Save write: the lines scrubbed as the persistent log is. A line's count is kept
        after its scrub (a search's scrub runs to the line's end); the lines between are scrubbed together."""
        parts, run = [], []
        for line in self.lines:
            match = COUNTED.fullmatch(line)
            if match is None:
                run.append(line)
                continue
            if run:
                parts.append(player_log.scrub('\n'.join(run)))
                run = []
            parts.append(player_log.scrub(match[1]) + line[len(match[1]):])
        if run:
            parts.append(player_log.scrub('\n'.join(run)))
        return '\n'.join(parts)

    def showEvent(self, event):
        super().showEvent(event)
        self.pending, self.recount = [], None
        self.view.setPlainText(self.text())
        bar = self.view.verticalScrollBar()
        bar.setValue(bar.maximum())

    def present(self):
        """Show log, right-click Playback log: shown, live, in front."""
        self.status.setText('')
        if self.isVisible():
            self.pending, self.recount = [], None
            self.view.setPlainText(self.text())
            self.view.verticalScrollBar().setValue(self.view.verticalScrollBar().maximum())
        self.show()
        self.come_forward()

    def come_forward(self):
        self.raise_()
        self.activateWindow()

    def keyPressEvent(self, event):
        """Esc closes it, as it closes the player's dialogs (the view, read-only, leaves Esc to it)."""
        if event.key() == Qt.Key.Key_Escape and not event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier:
            self.close()
            return
        super().keyPressEvent(event)

    # ---------------------------------------------------------------- the buttons
    def copy(self):
        if not self.lines:
            self.status.setText('Nothing to copy yet')
            return
        set_clipboard(self.shared_text() + '\n')
        self.status.setText(f'Copied {len(self.lines)} line{"s" if len(self.lines) != 1 else ""}')

    def ask_path(self):
        """Where Save… writes ('' when cancelled)."""
        folder = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
        path, _ = QFileDialog.getSaveFileName(self, 'Save Playback log', str(Path(folder) / default_name()),
                                              'Text files (*.txt)')
        return path

    def save(self):
        path = self.ask_path()
        if not path:
            return
        try:
            Path(path).write_text(self.shared_text() + '\n' if self.lines else '', encoding='utf-8')
        except OSError as error:
            self.status.setText(f'Not saved: {error.strerror or error}')
            return
        self.status.setText(f'Saved · {Path(path).name}')

    def open_folder(self):
        try:
            player_log.open_folder()
        except OSError as error:
            self.status.setText(f'The log folder could not be opened: {error.strerror or error}')
