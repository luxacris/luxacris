# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""A tour of the local player (hidden; docs/dev/control.md, design 11.35).

``python -m luxacris --local --tour <file> [--tour-results <file>]`` opens the player with a card
on the picture. A tour file is JSON: a title and steps, each a list of control-channel commands
(local_control: open, seek, pause, play, set, compare, speed, window) and a "Look for" text. The viewer
moves on with Next and back with Back; Flip before/after is Compare original; OK and Problem (with a
short note) answer the step. A step runs its commands in order. A video open waits for its own track list.
Commands on the video also wait while it loads, its track list is due or the renderer starts or restarts.
After 60 seconds the card says the video did not load. Opening a subtitle file adds it without a load wait.
After the commands the card waits for the viewer.

The answers go to a results JSON next to the tour (``<tour>.results.json``) or to the given path,
written again after every answer and every step, so a closed window keeps what was answered. It is
written off the GUI thread (a slow drive never holds the picture or the keys); a write that fails
is said on the card.

Keys while a tour runs, also from the sofa: Enter is Next, Backspace Back, the Compare key (B
unless rebound) flips, O answers OK and P Problem, H folds the card to its first line, the answer and
a step's problems (the picture clear to judge) and opens it again; a note, a new step or the tour's
end opens it. P starts a note typed at the player window and
shown on the card as it is typed: every key is the note's then (none reaches the player's own
bindings), Backspace deletes a character, Enter keeps the note and Esc drops it. A held key acts once
(its repeats are dropped). The card never takes activation or focus, as the console does not: the
keys reach the player window and the tour reads them first. A chord with Ctrl or Alt that types no
character (Ctrl+O, Alt+F4) stays the player's and Windows' while a note is typed. O, P and H are also
known by their Windows virtual keys, so they answer on a Cyrillic or other non-Latin layout; an input
method's composed text (IME) does not reach a note. P works while the settings sheet holds the keys
(it closes the sheet).

One card per window: a tour started on a window that runs one ends the older, whose answers are
written whole first and kept: the new tour writes beside them (``<name>.results-2.json``, ``-3``…).
"""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import threading
import time

from PySide6.QtCore import QEvent, QObject, QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QWindow
from PySide6.QtWidgets import (QAbstractSpinBox, QApplication, QComboBox, QFrame, QHBoxLayout, QLabel, QLayout,
                               QLineEdit, QPlainTextEdit, QPushButton, QScrollArea, QTextEdit, QVBoxLayout, QWidget)

from . import design_tokens as T
from . import atomic_file, local_control

RESULTS_SUFFIX = '.results.json'
LOAD_SECONDS = 60.0     # an open's file must load by then, and a held command waits that long, or the step says so
POLL_MS = 100           # how often a step's commands look whether an open has loaded
BUSY_MS = 500           # how often a command waits for a modal window or the preparation screen
WIDTH = 380             # the card's width at scale 1 (logical px)
WIDTH_MAX = 640         # its widest, for a text too tall at WIDTH (at most half the picture)
WIDTH_STEP = 60         # how much wider at a time
MARGIN = 16             # from the picture's left edge and from the status band
NEXT_KEYS = (Qt.Key.Key_Return, Qt.Key.Key_Enter)
BACK_KEYS = (Qt.Key.Key_Backspace,)
OK_KEY, PROBLEM_KEY, FOLD_KEY = Qt.Key.Key_O, Qt.Key.Key_P, Qt.Key.Key_H
NOTE_LIMIT = 500        # characters of a note
VIRTUAL_KEYS = {Qt.Key.Key_O: 0x4F, Qt.Key.Key_P: 0x50, Qt.Key.Key_H: 0x48}   # Windows' VK_O, VK_P, VK_H
ZERO_WIDTH = '\u200b'     # a break opportunity that shows nothing
LONG_WORD = re.compile(r'\S{31,}')   # longer than a line of the card holds: broken anywhere
TOUR_COMMANDS = ('open', 'seek', 'pause', 'play', 'set', 'compare', 'speed', 'window')
TEXT_FIELDS = (QLineEdit, QAbstractSpinBox, QPlainTextEdit, QTextEdit, QComboBox)
FOLLOW = (QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.WindowStateChange, QEvent.Type.Show,
          QEvent.Type.Hide)
# What a step waits for (on the card), and what its records say
LOADING = 'waiting for the video to load'
RENDERER_WAITING = {'start': 'waiting for the video renderer to start',
                    'restart': 'waiting for the video renderer to restart'}
RENDERER_STILL = {'start': 'the video renderer was still starting',
                  'restart': 'the video renderer was still restarting'}
NOT_LOADED = f'the video did not load in {LOAD_SECONDS:g} s'
NOT_OPENED = 'the video did not open'                   # the player's text for its failure follows
REPLACED = 'another open replaced it'
CLOSED = 'closed by Close file'
LEFT = 'left before the video loaded'                    # Next, Back, Finish or Close left its wait
SUBTITLE_NOT_ADDED = 'the subtitle file was not added'   # a subtitle file's open the player refused


class TourError(ValueError):
    """A tour file that cannot run: the text says where."""


def load_tour(path):
    """The tour in ``path``, checked: {'title', 'path', 'steps': [{'title', 'look_for', 'actions'}]}.
    An open's relative ``path`` is resolved against the tour file's folder."""
    path = Path(path).resolve()
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
    except OSError as error:
        raise TourError(f'the tour {path.name} could not be read: {error.strerror or error}') from None
    except ValueError as error:
        raise TourError(f'the tour {path.name} is not JSON: {error}') from None
    if not isinstance(data, dict) or not isinstance(data.get('steps'), list) or not data['steps']:
        raise TourError(f'the tour {path.name} has no "steps" list')
    steps = []
    for number, step in enumerate(data['steps'], 1):
        where = f'step {number}'
        if not isinstance(step, dict):
            raise TourError(f'{where} is not an object')
        look = step.get('look_for')
        if not isinstance(look, str) or not look.strip():
            raise TourError(f'{where} has no "look_for" text')
        actions = step.get('actions', [])
        if not isinstance(actions, list):
            raise TourError(f'{where}: "actions" is not a list')
        checked = []
        for action in actions:
            if not isinstance(action, dict) or action.get('cmd') not in TOUR_COMMANDS:
                raise TourError(f'{where}: an action is not one of {", ".join(TOUR_COMMANDS)}: {action!r}')
            action = dict(action)
            if action['cmd'] == 'open' and isinstance(action.get('path'), str):
                action['path'] = str((path.parent / action['path']).resolve())
            checked.append(action)
        title = step.get('title')
        steps.append({'title': title if isinstance(title, str) else '', 'look_for': look.strip(),
                      'actions': checked})
    title = data.get('title')
    return {'title': title if isinstance(title, str) else path.stem, 'path': str(path), 'steps': steps}


def results_path(tour_path, given=None):
    """Where the answers go: ``given``, else ``<tour>.results.json`` beside the tour."""
    if given:
        return Path(given).resolve()
    tour = Path(tour_path).resolve()
    return tour.with_name(tour.stem + RESULTS_SUFFIX)


def now_text():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


class TourCard(QWidget):
    """The card on the picture: a tool window of the player docked at the picture's left edge below
    the status band (clear of mpv's status lines and of the settings sheet on the right), never
    activated and never focused (the console's rule).

    Its size is set whole on every change (fit): the text wrapped at the card's width, the card wider
    when that is too tall for the picture, and the text scrolled (the buttons stay) when even the
    widest card is. A top-level window sized by adjustSize() kept a height computed before its text
    or its scale changed: Windows held the window at the layout's minimum while Qt drew a shorter
    card, so text was cut off and the old button rows stayed drawn below the new ones."""

    def __init__(self, player, runner):
        super().__init__(player, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.player, self.runner = player, runner
        self.k = None
        self.setObjectName('tourCard')
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        outer = QVBoxLayout(self)
        outer.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)     # fit() sets the size
        self.body = QWidget()
        self.body.setObjectName('tourBody')
        text = QVBoxLayout(self.body)
        text.setContentsMargins(0, 0, 0, 0)
        from .player_ui import MessageLabel, time_font
        self.caption = self._label('caption')
        self.caption.setFont(time_font(T.TYPE_CAPTION[0]))
        self.title = self._label('title')
        self.look = self._label('look')
        self.progress = self._label('progress')
        self.showing = self._label('showing')
        self.answer = self._label('answer')
        self.problem = MessageLabel('warning', margins=(28, 4, 0, 4))
        self.problem.setObjectName('problems')
        for widget in (self.caption, self.title, self.look, self.problem, self.progress, self.showing, self.answer):
            text.addWidget(widget)
        self.scroll = QScrollArea()
        self.scroll.setObjectName('tourScroll')
        self.scroll.setWidget(self.body)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.viewport().setAutoFillBackground(False)
        self.body.setAutoFillBackground(False)
        outer.addWidget(self.scroll)
        # The note being typed (Problem): a field drawn on the card, the text typed at the player window.
        self.note = self._label('note')
        self.note_hint = self._label('noteHint')
        self.note_hint.setText('Typing a note: Enter keeps it, Esc drops it, Backspace deletes')
        outer.addWidget(self.note)
        outer.addWidget(self.note_hint)
        first, second = QHBoxLayout(), QHBoxLayout()
        self.rows = (first, second)
        outer.addLayout(first)
        outer.addLayout(second)
        self.back = self._button('Back (Backspace)', runner.back, first)
        self.flip = self._button('', runner.flip, first)
        first.addStretch(1)
        self.fold = self._button('', runner.fold, first)
        self.ok = self._button('OK (O)', lambda: runner.answer('ok'), second)
        self.bad = self._button('Problem (P)', runner.problem, second)
        second.addStretch(1)
        self.next = self._button('Next (Enter)', runner.next, second, primary=True)
        self.problem.hide()
        self.note.hide()
        self.note_hint.hide()

    def _label(self, name):
        label = QLabel()
        label.setObjectName(name)
        label.setWordWrap(True)
        label.setTextFormat(Qt.TextFormat.PlainText)
        return label

    def _button(self, text, callback, row, primary=False):
        button = QPushButton(text)
        button.setObjectName('primary' if primary else 'plain')
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)     # the keys stay the player window's
        button.clicked.connect(lambda _=False: callback())
        row.addWidget(button)
        return button

    def restyle(self, k):
        if k == self.k:
            return
        self.k = k
        px = lambda value: max(1, round(value * k))     # noqa: E731
        self.layout().setContentsMargins(px(16), px(12), px(16), px(12))
        self.layout().setSpacing(px(6))
        self.body.layout().setSpacing(px(6))
        self.setStyleSheet(
            f'QWidget#tourCard {{ background: {T.SURFACE_RAISED}; border: 1px solid {T.SEPARATOR}; '
            f'border-radius: {px(8)}px; }} '
            f'QScrollArea#tourScroll, QWidget#tourBody {{ background: transparent; border: none; }} '
            f'QLabel {{ color: {T.TEXT_PRIMARY}; font-size: {px(T.TYPE_BODY[0])}px; background: transparent; }} '
            f'QLabel#caption, QLabel#progress, QLabel#showing, QLabel#answer, QLabel#noteHint {{ '
            f'color: {T.TEXT_SECONDARY}; font-size: {px(T.TYPE_CAPTION[0])}px; }} '
            f'QLabel#note {{ background: {T.SURFACE_OVERLAY}; border: {px(2)}px solid {T.ACCENT}; '
            f'border-radius: {px(6)}px; padding: {px(6)}px {px(8)}px; }} '
            f'QLabel#title {{ font-weight: {T.TYPE_BODY_STRONG[1]}; }} '
            f'QLabel#problems {{ color: {T.WARNING}; font-size: {px(13)}px; }} '
            f'QPushButton {{ color: {T.TEXT_PRIMARY}; background: transparent; border: 1px solid {T.BORDER_CONTROL}; '
            f'border-radius: {px(8)}px; padding: {px(6)}px {px(10)}px; font-size: {px(13)}px; }} '
            f'QPushButton:hover {{ background: {T.rgba(T.TINT, T.TINT_HOVER)}; }} '
            f'QPushButton#primary {{ color: {T.TEXT_ON_ACCENT}; background: {T.ACCENT}; border: none; '
            f'font-weight: {T.TYPE_BODY_STRONG[1]}; }} '
            f'QPushButton#primary:hover {{ background: {T.ACCENT_HOVER}; }} '
            f'QPushButton#primary:pressed {{ background: {T.ACCENT_PRESSED}; }}')

    def place(self):
        """Docked at the picture's left edge, below the status band, at the console's scale, sized to
        show its text whole in the picture between that band and the console (fit), so the console,
        shown when the pointer moves, never covers the card's buttons."""
        from .player_ui import Controls, status_band, ui_scale
        p = self.player
        self.restyle(ui_scale(p))
        area = p.menu_area()
        margin = round(MARGIN * self.k)
        top = status_band(area.height()) + margin
        # The console's height at the card's scale: the console takes a new scale only after the window's
        # own events, which may come after this placing.
        bottom = max(1, round(Controls.HEIGHT * self.k)) if area is p.video else 0
        self.fit(area.width() - 2 * margin, area.height() - top - bottom - margin, area.width() // 2)
        point = area.mapToGlobal(QPoint(margin, top))
        if point != self.pos():
            self.move(point)

    def fit(self, room_width, room_height, half_width):
        """Set the card's size: WIDTH (at the scale) when its text fits ``room_height`` there, else wider
        (up to WIDTH_MAX or ``half_width``, clear of the settings sheet on the right) until it does; at
        the widest, the text scrolls and the note and the buttons keep their place."""
        k = self.k
        px = lambda value: max(1, round(value * k))     # noqa: E731
        self.ensurePolished()           # the scale's fonts, before any text is measured
        margins = self.layout().contentsMargins()
        narrowest = max(px(WIDTH) // 2, min(px(WIDTH), room_width))
        # A row of buttons shows whole (a Compare key rebound to a chord makes Flip's longer)
        for row in self.rows:
            row.invalidate()            # its hint from the buttons' texts now
        buttons = max(row.sizeHint().width() for row in self.rows) + margins.left() + margins.right()
        narrowest = max(narrowest, min(buttons, room_width))
        widest = max(narrowest, min(px(WIDTH_MAX), half_width, room_width))
        width = narrowest
        while True:
            body = self.body.heightForWidth(width - margins.left() - margins.right())
            height = self._height(width, body)
            if height <= room_height or width >= widest:
                break
            width = min(widest, width + px(WIDTH_STEP))
        # No scroll bar while the text fits: one shown for a moment would keep its width from the text,
        # which then wraps taller than measured and scrolls after all.
        bars = Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        if height > room_height:
            # The widest card is still too tall: its text scrolls in what the rest leaves.
            bars = Qt.ScrollBarPolicy.ScrollBarAsNeeded
            rest = self._height(width, 0)
            body = max(px(T.TYPE_BODY[0]) * 3, room_height - rest)
            height = self._height(width, body)
        self.scroll.setVerticalScrollBarPolicy(bars)
        self.setFixedSize(width, height)

    def _height(self, width, body):
        self.scroll.setFixedHeight(body)
        layout = self.layout()
        layout.invalidate()
        return max(layout.totalHeightForWidth(width), layout.totalMinimumSize().height())

    def follow(self):
        """Shown, in place, while the player window shows; hidden with it (or while it is minimized)."""
        p = self.player
        if p.isVisible() and not p.isMinimized() and not self.runner.closed:
            self.place()
            if not self.isVisible():
                self.show()
        elif self.isVisible():
            self.hide()

    def show_step(self, view):
        """Draw ``view`` (TourRunner.view)."""
        self.caption.setText(view['caption'])
        self.title.setText(view['title'])
        self.title.setVisible(bool(view['title']))
        self.look.setText(view['look'])
        self.problem.setText(view['problems'])
        self.problem.setVisible(bool(view['problems']))
        self.progress.setText(view['progress'])
        self.progress.setVisible(bool(view['progress']))
        self.answer.setText(wrap_long_words(view['answer']))
        self.answer.setVisible(bool(view['answer']))
        self.showing.setText(view['showing'])
        self.showing.setVisible(bool(view['showing']))
        self.note.setText(wrap_long_words(view['note']))
        self.note.setVisible(bool(view['note']))
        self.note_hint.setVisible(bool(view['note']))
        self.flip.setText(view['flip'])
        self.back.setEnabled(view['can_back'])
        self.next.setText(view['next'])
        self.fold.setText(view['fold'])
        self.look.show()
        self.next.show()
        for button in (self.ok, self.bad, self.flip):
            button.setVisible(not view['finished'])
        self.back.setVisible(not view['finished'])
        self.fold.setVisible(not view['finished'] and not view['note'])
        if view['folded']:
            # Folded: the caption, the answer, a step's problems, a refused flip and the button that opens
            # the card again, the picture clear around them
            for widget in (self.title, self.look, self.showing, self.back, self.flip, self.ok, self.bad,
                           self.next):
                widget.hide()
            if not view['progress'].startswith('Flip:'):
                self.progress.hide()
        if self.isVisible():
            self.place()


class TourRunner(QObject):
    """Runs ``tour`` (load_tour) on ``window``, through the control channel's commands."""

    saved = Signal(str)     # a results write ended: '' or why it failed (from the writing thread)

    def __init__(self, window, tour, results, control=None, owns_window=False):
        super().__init__(window)
        self.window = window
        self.owns_window = owns_window   # the window was opened for the tour: Close at the end closes it
        self.tour = tour
        self.results_file = Path(results)
        self.earlier = ()          # the results files of the tours run on this window before this one
        self.control = control or local_control.Control(window)
        self.index = 0
        self.finished = False
        self.closed = False
        self.note_text = None            # the note being typed (Problem), None when none is
        self.folded = False              # the card shows its first line only (H)
        self.running = False             # a step's commands are still running
        self.waiting = ''                # what the commands wait for (shown on the card)
        self.save_problem = ''
        self._token = 0                  # the step run's id: Next or Back mid-run ends the older run
        self._put_back = {}              # the speed and window the tour's actions changed (_restore)
        self._pending = []
        self._open = None                # (the window's local_open.Open the step's open asked, its record)
        self._failed_open = None         # that open once it failed, until the step's next open
        self._until = None               # when the wait running (for that open, or a held command) runs out
        self._closes = 0                 # the window's Close files when a command's hold began
        self._write_lock = threading.Lock()
        self._write_text = None          # the newest results not yet written
        self._writer = None              # the thread writing them
        self.saved.connect(self._saved)
        self.answers = [{'step': number, 'title': step['title'], 'look_for': step['look_for'],
                         'answer': None, 'note': '', 'answered_at': None, 'compare': None,
                         'visits': 0, 'actions': [], 'stopped': False, 'running': False}
                        for number, step in enumerate(tour['steps'], 1)]
        self.started = now_text()
        self.card = TourCard(window, self)

    # ------------------------------------------------------------ running
    def start(self):
        QApplication.instance().installEventFilter(self)
        self.window.compare.toggled.connect(self._compare_changed)
        self.go(0)
        self.card.follow()

    def close(self):
        """The tour ends here (Close on its last card, or the window's own close): the card goes, the keys
        are the player's again. A step whose actions still ran or waited is written once more (``running``
        false, and its open's record says how it ended: _leave); else the results file stays as last written.
        Close on the last card also closes the window when it was opened for the tour (``owns_window``:
        ``--tour``)."""
        if self.closed:
            return
        if self._leave():
            self.save()
        self.closed = True
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        try:
            self.window.compare.toggled.disconnect(self._compare_changed)
        except (RuntimeError, TypeError):
            pass
        self.card.hide()
        self.card.deleteLater()
        self._restore()

    def _restore(self):
        """The speed and the window as they were before the tour's first ``speed`` and ``window`` actions."""
        w = self.window
        if 'speed' in self._put_back:
            w.speed.setValue(self._put_back['speed'])
        if 'window' in self._put_back:
            geometry, full = self._put_back['window']
            if not full and not w.isFullScreen():   # else the action was refused, or the viewer went full screen
                w.restoreGeometry(geometry)         # its normal size too, and maximized when it was

    def go(self, index):
        self._leave()
        self.index = index
        self.note_text = None
        self.folded = False              # a new step's text is read first
        record = self.answers[index]
        record['visits'] += 1
        record['actions'] = []
        record['stopped'] = False
        self._pending = list(self.tour['steps'][index]['actions'])
        self._set_running(bool(self._pending))
        self.waiting = ''
        self.save()
        self.render()
        self._run(self._token)

    def _run(self, token):
        """The step's next command, once nothing owns the window, its open has loaded, and a start or restart of
        the video renderer and the video on its way are waited out."""
        if token != self._token:
            return
        w = self.window
        renderer = self._renderer()
        if self._open is not None:
            outcome = self._outcome()
            if not outcome and _monotonic() < self._until:
                self._wait(token, RENDERER_WAITING.get(renderer, LOADING), POLL_MS)
                return
            self._until = None
            self._ended(outcome, self._late(renderer))
        if self._failed_open is not None and w.asked_open is not self._failed_open and self._pending:
            # The step's open failed, and another open (the viewer's, a client's) has been asked since: as for an
            # open replaced, the step's later commands would act on its video
            self._stop(self._record(self._pending.pop(0), {'ok': False}), f'not run: {REPLACED}')
        held = bool(self._pending) and self._pending[0]['cmd'] != 'open'
        if held and self._until is None and self._under_way():
            # The renderer starting or restarting, or an open on its way, holds the command: it would be refused,
            # reach the renderer about to go, or act on the video before (an open goes on: it replaces that one)
            self._until, self._closes = _monotonic() + LOAD_SECONDS, w.closes
        if held and self._until is not None:
            under_way, closed = self._under_way(), w.closes != self._closes
            if under_way and not closed and _monotonic() < self._until:
                self._wait(token, RENDERER_WAITING.get(renderer, LOADING), POLL_MS)
                return
            self._until = None
            if under_way or closed:
                # Close file ended what it waited for (a video opened after it is not the step's), or the wait ran
                # out: the command is not run, and the step stops
                entry = self._record(self._pending.pop(0), {'ok': False})
                self._stop(entry, f'not run: {CLOSED if closed else self._late(renderer)}')
            elif not w.loaded and w.asked_open.outcome == 'failed':
                # nothing plays, and the newest open failed: its reason
                self._record(self._pending.pop(0), {'ok': False,
                                                    'error': f'not run: {w.asked_open.reason or NOT_OPENED}'})
        if not self._pending:
            self._set_running(False)
            self.waiting = ''
            self.save()
            self.render()
            return
        action = self._pending[0]
        busy = self.control.busy() if action['cmd'] in local_control.MUTATING else ''
        if busy:
            self._wait(token, busy, BUSY_MS)
            return
        self._pending.pop(0)
        if action['cmd'] == 'open':
            self._failed_open = None     # the step's next open: the commands after it are for its video
        if action['cmd'] == 'open' and self._playing(action.get('path')):
            # An open of the file that plays (a step replayed by Back, or one after a step on that file): it is
            # not opened again, its time is a seek on it (a reopen would start it playing after the step's pause)
            answer = ({'ok': True} if action.get('time') is None
                      else self.control.handle({'cmd': 'seek', 'time': action['time']}))
            self._record(action, answer)
            QTimer.singleShot(0, self, lambda: self._run(token))
            return
        opens, shown = w.asked_open, w.error_banner.shown
        if action['cmd'] == 'speed':
            self._put_back.setdefault('speed', w.speed.value())
        elif action['cmd'] == 'window':
            self._put_back.setdefault('window', (w.saveGeometry(), w.isFullScreen()))
        answer = self.control.handle(action)
        entry = self._record(action, answer)
        if action['cmd'] == 'open' and answer.get('ok') and w.asked_open is not opens:
            self._open, self._until = (w.asked_open, entry), _monotonic() + LOAD_SECONDS   # the window counted it
        elif action['cmd'] == 'open' and answer.get('ok') and w.error_banner.shown > shown:
            # a subtitle file (no open counted) the player refused, with no video to go with: it says why
            self._failed(entry, f'{SUBTITLE_NOT_ADDED}: {w.error_banner.message()}')
        QTimer.singleShot(0, self, lambda: self._run(token))

    @staticmethod
    def _late(renderer):
        """What a wait that ran out says: the video did not load, and what still held it."""
        return f'{NOT_LOADED}: {RENDERER_STILL[renderer]}' if renderer else NOT_LOADED

    def _renderer(self):
        """'restart' while a restart of the video renderer is due (the new renderer opens the video again),
        'start' while an open waits for the renderer to start (the window opens it once the renderer is
        ready), else ''."""
        w = self.window
        return ('restart' if getattr(w, 'restart_pending', False)
                else 'start' if getattr(w, 'initial_source', '') else '')

    def _under_way(self, *, tracks=True):
        """The window's video is on its way: the renderer starts or restarts, an open is on its way
        (open_on_its_way), or a file loads. Commands also wait for that file's track list."""
        w = self.window
        return bool(w.loading or (tracks and w.waiting_for_tracks) or self._renderer() or w.open_on_its_way())

    def _playing(self, path):
        """``path`` plays and stays: nothing else is under way."""
        w = self.window
        playing = getattr(w, 'local_path', '') or ''
        if self._under_way(tracks=False):     # its tracks can still be on their way when this same file plays
            return False
        return bool(path and playing and w.loaded
                    and os.path.normcase(os.path.abspath(playing)) == os.path.normcase(os.path.abspath(path)))

    def _outcome(self):
        """How the step's open stands, read from its record (the window's local_open.Open its action asked):
        'closed' or 'failed' (its own failure); '' while the window's video is under way; 'replaced' (a newer
        open asked, the viewer's or a client's, whatever it opens, unless it failed while the step's open was held
        for the renderer: then the step's open is the window's again); 'loaded' (its video plays); else
        'failed'."""
        w, record = self.window, self._open[0]
        if record.outcome:
            return record.outcome
        if self._under_way():
            return ''
        return 'replaced' if w.asked_open is not record else 'loaded' if w.loaded else 'failed'

    def _ended(self, outcome, why):
        """The step's open waited for has ``outcome``, or none (its wait ended: ``why``): its one record says how it
        ended. An open replaced or closed stops the step: its later commands would act on another video, or on
        none. One not loaded leaves the commands up to the step's next open not run: they would wait for the same
        load (the next open goes on). One failed is kept until the step's next open (_run)."""
        record, entry = self._open
        self._open = None
        if outcome == 'failed':
            self._failed_open = record
            self._failed(entry, NOT_OPENED + (f': {record.reason}' if record.reason else ''))
        elif outcome in ('replaced', 'closed'):
            self._stop(entry, REPLACED if outcome == 'replaced' else CLOSED)
        elif not outcome:
            self._failed(entry, why)
            while self._pending and self._pending[0]['cmd'] != 'open':
                self._record(self._pending.pop(0), {'ok': False, 'error': f'not run: {why}'})

    def _wait(self, token, why, ms):
        if why != self.waiting:
            self.waiting = why
            self.render()
        QTimer.singleShot(ms, self, lambda: self._run(token))

    def _record(self, action, answer):
        """The command's record in the step's results (and on the card): the entry."""
        entry = {'action': action, 'ok': bool(answer.get('ok'))}
        if not answer.get('ok'):
            entry['error'] = answer.get('error', '')
        elif action['cmd'] == 'set':
            entry['row'] = answer.get('row')
            entry['status'] = answer.get('status')
        self.answers[self.index]['actions'].append(entry)
        self.render()
        return entry

    def _failed(self, entry, error):
        """A recorded command failed after all (an open that did not load): its record says why."""
        entry['ok'] = False
        entry['error'] = error
        self.render()

    def _stop(self, entry, error):
        """``entry`` failed with ``error``, and the step's later commands are not run (the step's ``stopped``)."""
        stopped = bool(self._pending)
        self._failed(entry, error + (' (the step stopped here)' if stopped else ''))
        self.answers[self.index]['stopped'] = stopped
        self._pending = []

    def _leave(self):
        """The step's commands end where they are (Next, Back, Finish, Close): its open waited for says how it
        ended, or that it was left (-> True when the step was running: its results changed)."""
        self._token += 1
        self._pending = []
        was = self.running
        if self._open is not None:
            self._ended(self._outcome(), LEFT)
        self._until = self._failed_open = None
        self._set_running(False)
        self.waiting = ''
        return was

    def _set_running(self, running):
        """The step's commands run (or wait), or have ended: on the card and in the step's results."""
        self.running = running
        self.answers[self.index]['running'] = running

    # ------------------------------------------------------------ the viewer's controls
    def next(self):
        if self.note_text is not None:
            return self.keep_note()
        if self.finished:
            self.close()
            if self.owns_window:
                self.window.close()
            return
        if self.index + 1 < len(self.answers):
            return self.go(self.index + 1)
        self.finished = True
        self.folded = False              # the end, and where the answers are, read whole
        self._leave()
        self.save()
        self.render()

    def back(self):
        if self.note_text is not None or self.finished or self.index == 0:
            return
        self.go(self.index - 1)

    def fold(self):
        """The card folds to its first line, or opens again; not while a note is typed (it is typed on the
        open card) or once the tour has finished."""
        if self.note_text is not None or self.finished:
            return
        self.folded = not self.folded
        self.render()

    def flip(self):
        if self.finished:
            return
        answer = self.control.handle({'cmd': 'compare'})
        if not answer.get('ok'):
            self.waiting = 'Flip: ' + answer.get('error', '')
        self.render()

    def answer(self, kind, note=''):
        if self.finished:
            return
        record = self.answers[self.index]
        record.update(answer=kind, note=note, answered_at=now_text(), compare=self.window.compare.isChecked())
        self.note_text = None
        self.save()
        self.render()

    def problem(self):
        """A note starts: typed at the player window (its keys are the note's until Enter or Esc). An
        open settings sheet would hold the keys: it closes."""
        if self.finished:
            return
        menu = getattr(self.window, 'settings_menu', None)
        if menu is not None and menu.isVisible():
            menu.hide()
        self.note_text = ''
        self.folded = False              # the note is typed on the open card
        self.render()

    def keep_note(self):
        note, self.note_text = self.note_text or '', None
        self.answer('problem', note.strip())

    def drop_note(self):
        self.note_text = None
        self.render()

    def _compare_changed(self, _checked):
        self.render()

    # ------------------------------------------------------------ keys
    def eventFilter(self, watched, event):
        kind = event.type()
        if kind == QEvent.Type.Close and watched is self.window:
            self.close()               # the speed and the window put back before the window saves them
            return False
        if kind in FOLLOW and watched is self.window:
            self.card.follow()         # the card follows the window (no timer)
            return False
        if kind == QEvent.Type.ShortcutOverride and self.note_text is not None and self._ours(watched):
            if _chord(event):
                return False      # Ctrl+O, Alt+F4 and the like stay the player's and Windows'
            event.accept()        # while a note is typed, Esc and every other key are the note's
            return True
        if kind != QEvent.Type.KeyPress:
            return False
        if not self._ours(watched):
            # The settings sheet, open as a popup, holds the keys: P still starts a note (and closes it).
            if (self.note_text is None and not self.finished and self._in_sheet(watched)
                    and not event.isAutoRepeat() and _plain(event) and _is_key(event, PROBLEM_KEY)):
                self.problem()
                return True
            return False
        from .local_features import typed_key
        # The key as the player's own filter reads it: a Compare key of Ctrl and a symbol flips here too.
        key, modifiers = typed_key(event), event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
        if self.note_text is not None:
            if _chord(event):
                return False          # a chord without a character: the player's or Windows' (AltGr types)
            if event.isAutoRepeat() and key in NEXT_KEYS + (Qt.Key.Key_Escape,):
                return True           # a held Enter or Esc acts once
            if key in NEXT_KEYS:
                self.keep_note()
            elif key == Qt.Key.Key_Escape:
                self.drop_note()
            elif key == Qt.Key.Key_Backspace:
                self.note_text = self.note_text[:-1]
                self.render()
            elif event.text() and event.text().isprintable() and len(self.note_text) < NOTE_LIMIT:
                self.note_text += event.text()
                self.render()
            return True
        if isinstance(QApplication.focusWidget(), TEXT_FIELDS):
            return False          # a field of the window types its own keys
        if event.isAutoRepeat():
            # A held key acts once: its repeats are dropped, not given to the player either.
            return self._is_flip(key, event.modifiers()) or (_plain(event) and (
                key in NEXT_KEYS + BACK_KEYS or any(_is_key(event, k) for k in (OK_KEY, PROBLEM_KEY, FOLD_KEY))))
        if self._is_flip(key, event.modifiers()):
            self.flip()           # the Compare key, as the player has it bound
            return True
        if modifiers != Qt.KeyboardModifier.NoModifier:
            return False          # Shift+P and the like stay the player's
        if key in NEXT_KEYS:
            self.next()
        elif key in BACK_KEYS:
            self.back()
        elif _is_key(event, OK_KEY) and not self.finished:
            self.answer('ok')
        elif _is_key(event, PROBLEM_KEY) and not self.finished:
            self.problem()
        elif _is_key(event, FOLD_KEY) and not self.finished:
            self.fold()
        else:
            return False
        return True

    def _is_flip(self, key, modifiers):
        """The key is the player's Compare key (B unless rebound: local_keys)."""
        keymap = getattr(self.window, 'keymap', None)
        if keymap is None or self.finished:
            return False
        from .local_features import key_id
        action = keymap.lookup(key_id(key, modifiers))
        return action is not None and action.id == 'compare'

    def _ours(self, watched):
        """A key for the player: sent to its window, its console or the card. Qt delivers a key to the
        native window (the QWindow) before the focused widget, and the player's own key filter acts on
        its bindings there: the tour takes its keys at that first stop, or a note typed at the window
        lost every letter the player binds (S, A, M, F, the digits...) to the player's actions."""
        return _belongs(watched, (self.window, self.card, getattr(self.window, 'controls', None)))

    def _in_sheet(self, watched):
        """A key sent to the open settings sheet (a popup: its own window), where no text field of it
        has the focus."""
        menu = getattr(self.window, 'settings_menu', None)
        if menu is None or not menu.isVisible() or not _belongs(watched, (menu,)):
            return False
        return not isinstance(menu.focusWidget(), TEXT_FIELDS)

    # ------------------------------------------------------------ the card and the results
    def view(self):
        """What the card shows now."""
        steps = len(self.answers)
        record = self.answers[self.index]
        step = self.tour['steps'][self.index]
        key = self.window.key_text('compare') if hasattr(self.window, 'key_text') else 'B'
        showing = 'showing the original' if self.window.compare.isChecked() else 'showing the processed picture'
        problems = [f"{entry['action']['cmd']}: {entry['error']}" for entry in record['actions'] if not entry['ok']]
        if self.save_problem:
            problems.append(self.save_problem)
        if self.finished:
            answered = sum(1 for r in self.answers if r['answer'])
            return {'caption': self.tour['title'], 'title': 'Tour finished',
                    'look': f'{answered} of {steps} steps answered. The answers are in {self.results_file.name}.',
                    'problems': ' · '.join(problems[-1:]) if self.save_problem else '', 'progress': '',
                    'answer': '', 'note': '', 'flip': '', 'showing': '', 'can_back': False, 'next': 'Close (Enter)',
                    'finished': True, 'folded': self.folded, 'fold': self._fold_text()}
        progress = (self.waiting[:1].upper() + self.waiting[1:] + '…') if self.waiting else ''
        answer = ''
        if record['answer'] == 'ok':
            answer = 'Your answer: OK'
        elif record['answer'] == 'problem':
            answer = 'Your answer: Problem' + (f' · {record["note"]}' if record['note'] else '')
        # The note being typed, with a caret: the field on the card shows each key as it is typed.
        note = f'Note: {self.note_text}▏' if self.note_text is not None else ''
        return {'caption': f'{self.tour["title"]} · Step {self.index + 1} of {steps}',
                'title': step['title'], 'look': f'Look for: {step["look_for"]}',
                'problems': ' · '.join(problems), 'progress': progress, 'answer': answer, 'note': note,
                'flip': f'Flip before/after ({key})' if key else 'Flip before/after',
                'showing': showing[:1].upper() + showing[1:],
                'can_back': self.index > 0, 'next': 'Next (Enter)' if self.index + 1 < steps else 'Finish (Enter)',
                'finished': False, 'folded': self.folded, 'fold': self._fold_text()}

    def _fold_text(self):
        return 'Show the step (H)' if self.folded else 'Fold (H)'

    def render(self):
        if not self.closed:
            self.card.show_step(self.view())

    def results(self):
        return {'tour': self.tour['path'], 'title': self.tour['title'], 'started': self.started,
                'updated': now_text(), 'finished': self.finished, 'steps': self.answers}

    def save(self):
        """Write the results file whole, off the GUI thread: the newest results win, one write at a
        time (a temporary file replaced in one step)."""
        text = json.dumps(self.results(), ensure_ascii=False, indent=2) + '\n'
        with self._write_lock:
            self._write_text = text
            if self._writer is not None:
                return              # the running writer takes it next
            # Not a daemon: a write still running when the window closes ends before the process.
            self._writer = threading.Thread(target=self._write, name='tour results', daemon=False)
            self._writer.start()

    def _write(self):
        target = self.results_file
        while True:
            with self._write_lock:
                text, self._write_text = self._write_text, None
                if text is None:
                    self._writer = None
                    return
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                atomic_file.write_text(target, text)
                problem = ''
            except OSError as error:
                problem = f'the answers could not be saved to {target.name}: {error.strerror or error}'
            try:
                self.saved.emit(problem)
            except RuntimeError:
                pass                # the runner is gone (its window closed)

    def _saved(self, problem):
        if problem != self.save_problem:
            self.save_problem = problem
            self.render()

    def wait_saved(self, timeout=10.0):
        """True once no write is running or waiting (for tests and the window's close)."""
        deadline = time.monotonic() + timeout      # not _monotonic: a test's clock may stand still
        while time.monotonic() < deadline:
            with self._write_lock:
                writer = self._writer
            if writer is None:
                return True
            writer.join(0.05)
        return False


def _belongs(watched, tops):
    """``watched`` (a widget, or a native window: Qt's first stop for a key) is in one of ``tops``."""
    if isinstance(watched, QWindow):
        return any(top is not None and top.windowHandle() is watched for top in tops)
    return isinstance(watched, QWidget) and watched.window() in tops


def _plain(event):
    return event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier == Qt.KeyboardModifier.NoModifier


def _chord(event):
    """A key with Ctrl or Alt that types no character (Ctrl+O, Ctrl+Right, Alt+F4): never a note's.
    AltGr (Ctrl+Alt on Windows) typing a character is."""
    held = event.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier)
    text = event.text()
    return bool(held) and not (text and text.isprintable())


def _is_key(event, key):
    """``event`` is the letter key ``key`` (O, P, H): by Qt's key, or by its Windows virtual key, which is
    the Latin letter's on every layout (on a Cyrillic layout Qt names the key by its Cyrillic letter)."""
    if event.key() == key:
        return True
    return os.name == 'nt' and event.nativeVirtualKey() == VIRTUAL_KEYS.get(key)


def wrap_long_words(text):
    """``text`` with a break opportunity (U+200B) between the characters of each word longer than 30
    characters, so such a word wraps at the card's edge instead of running past it; other words wrap
    whole, at their spaces."""
    return LONG_WORD.sub(lambda word: ZERO_WIDTH.join(word.group()), text)


def _monotonic():
    return time.monotonic()


def start(window, tour_file, results=None):
    """Load ``tour_file`` and start it on ``window``; the runner, or the TourError's text shown as the
    window's error."""
    try:
        tour = load_tour(tour_file)
    except TourError as error:
        window.error_banner.show_error(f'The tour cannot run: {error}')
        return None
    target = results_path(tour_file, results)
    older = getattr(window, 'tour', None)
    earlier = ()
    if isinstance(older, TourRunner):
        # One card per window: the older tour ends, its answers written whole first, and kept: the new
        # tour writes beside them and every earlier tour's on this window (kept_beside), not over them.
        older.close()
        older.wait_saved()
        earlier = older.earlier + (older.results_file,)
        target = kept_beside(target, earlier)
    runner = TourRunner(window, tour, target, owns_window=True)
    runner.earlier = earlier
    runner.start()
    return runner


def kept_beside(target, earlier):
    """``target``, or, when an earlier tour on the window wrote there, where the new tour writes instead:
    ``<name>.results-2.json``, ``-3``… beside it, the first no tour wrote and that is not there yet."""
    target = Path(target)
    taken = {os.path.normcase(os.path.abspath(path)) for path in earlier}
    same = lambda path: os.path.normcase(os.path.abspath(path)) in taken  # noqa: E731
    if not same(target):
        return target
    number = 2
    while True:
        candidate = target.with_name(f'{target.stem}-{number}{target.suffix}')
        if not same(candidate) and not candidate.exists():
            return candidate
        number += 1
