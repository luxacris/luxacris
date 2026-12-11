# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Keyboard shortcuts of the Local Player (design 11.3).

One registry (``Keymap``) holds every action the keyboard reaches: the
window's own (``window_actions``) and the features' (``Feature.actions``).
``LocalPlayerWindow.key_action`` looks a key up here; the context menu's key
hints, the control bar's tooltips and the Keyboard shortcuts editor
(``ShortcutsDialog``) read the same bindings, so they always name the key in
effect.

User changes are stored per action in QSettings ``keys/<action id>`` as
portable QKeySequence text, several keys joined by "; " (QKeySequence's own
list format; an empty string unbinds the action). Unknown ids and keys that do
not parse are ignored, so a hand-edited or newer settings file never breaks
the keyboard.

Fixed keys are listed but never rebound: Escape (a QShortcut: it cancels Up
next, then leaves full screen), the digit row (seek to 0-90 %) and the media
keys. The media keys stay fixed because the Windows media flyout and SMTC
buttons are routed through the same entries (local_shell.button); unbinding
one would silently break the flyout's button.
"""
from PySide6.QtCore import QEvent, Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QScrollArea,
                               QVBoxLayout, QWidget)

from . import design_tokens as T
from .local_features import Action, key_id, typed_key
from .player_ui import KEY_TABLE, STYLE, icon

K, M = Qt.Key, Qt.KeyboardModifier
PORTABLE = QKeySequence.SequenceFormat.PortableText
PREFIX = 'keys/'
GROUPS = ('Playback', 'Audio', 'Subtitles', 'Picture', 'Files', 'Window')
MODIFIER_KEYS = frozenset({K.Key_Shift, K.Key_Control, K.Key_Alt, K.Key_AltGr, K.Key_Meta, K.Key_CapsLock,
                           K.Key_NumLock, K.Key_ScrollLock, K.Key_unknown, 0})
MODIFIER_FLAGS = {K.Key_Control: M.ControlModifier, K.Key_Alt: M.AltModifier, K.Key_Shift: M.ShiftModifier,
                  K.Key_Meta: M.MetaModifier}
MODIFIER_NAMES = ((M.ControlModifier, 'Ctrl'), (M.AltModifier, 'Alt'), (M.ShiftModifier, 'Shift'),
                  (M.MetaModifier, 'Meta'))
# The home page's list keeps these (without modifiers), whatever is bound to them.
HOME_LIST_KEYS = frozenset({K.Key_Up, K.Key_Down, K.Key_Left, K.Key_Right, K.Key_Return, K.Key_Enter,
                            K.Key_Delete, K.Key_Home, K.Key_End, K.Key_PageUp, K.Key_PageDown})


def window_actions(w):
    """The window's own actions; their labels, groups and default keys are player_ui.KEY_TABLE's
    (shared with the YouTube window). A str callback names a window method, looked up when the
    key is pressed."""
    def A(id, callback=None, **kw):
        label, group, keys = KEY_TABLE[id]
        return Action(id, label, group, keys, callback, **kw)
    return [
        A('pause', 'toggle_pause'),
        A('back_5', lambda: w.seek_relative(-5)),
        A('forward_5', lambda: w.seek_relative(5)),
        A('back_10', lambda: w.seek_relative(-10)),
        A('forward_10', lambda: w.seek_relative(10)),
        A('back_60', lambda: w.seek_relative(-60)),
        A('forward_60', lambda: w.seek_relative(60)),
        A('start_over', 'start_over'),
        A('previous_chapter', lambda: w.step_chapter(-1)),
        A('next_chapter', lambda: w.step_chapter(1)),
        A('previous_frame', lambda: w.frame_step(False)),
        A('next_frame', lambda: w.frame_step(True)),
        A('up_next_now', 'play_up_next', when=lambda: w.up_next_active()),
        A('speed_down', lambda: w.change_speed(-1)),
        A('speed_up', lambda: w.change_speed(1)),
        A('speed_reset', lambda: w.change_speed(0)),
        # key_action seeks by the digit pressed.
        A('seek_percent', fixed=True),
        A('media_toggle', 'toggle_pause', fixed=True),
        A('media_play', lambda: w._set_pause(False), fixed=True),
        A('media_pause', lambda: w._set_pause(True), fixed=True),
        A('volume_up', lambda: w.change_volume(5)),
        A('volume_down', lambda: w.change_volume(-5)),
        A('mute', 'toggle_mute'),
        A('next_audio', 'cycle_audio'),
        # On the home page too: the delay of the device the next file opens on (its delay page names them)
        A('audio_later', lambda: w.nudge_audio_delay(10), home=True),
        A('audio_earlier', lambda: w.nudge_audio_delay(-10), home=True),
        A('captions', 'toggle_captions'),
        A('next_subtitles', 'cycle_subtitles'),
        A('subtitles_earlier', lambda: w.nudge_subtitle_delay(-0.1)),
        A('subtitles_later', lambda: w.nudge_subtitle_delay(0.1)),
        A('compare', 'toggle_compare'),
        A('open_file', 'open_file', home=True),
        A('open_folder', 'open_folder', home=True),
        A('open_url', 'open_url', home=True),
        A('close_file', 'close_file', home=True),
        A('undo_remove', 'undo_remove', home=True, when=lambda: w.undo_offered()),
        A('previous_file', lambda: w.play_neighbor(-1)),
        A('next_file', lambda: w.play_neighbor(1)),
        A('media_previous', lambda: w.play_neighbor(-1), fixed=True),
        A('media_next', lambda: w.play_neighbor(1), fixed=True),
        A('fullscreen', 'toggle_fullscreen', home=True),
        A('theater', 'toggle_theater'),
        A('info', 'toggle_info'),
        A('shortcuts', 'show_shortcuts', home=True),
        A('user_guide', 'show_guide', home=True),
        *(A(f'menu_{page}', lambda page=page: w.toggle_block(page), home=True)
          for page in ('audio', 'subtitles', 'queue', 'video', 'display', 'post', 'copy')),
        A('on_top', 'toggle_on_top', home=True),
        A('size_50', lambda: w.size_window(0.5)),
        A('size_100', lambda: w.size_window(1.0)),
        A('size_200', lambda: w.size_window(2.0)),
        A('size_fit', lambda: w.size_window(None)),
        # The base window's QShortcut (it also works while a text field has focus).
        A('escape', fixed=True, home=True),
    ]


def combo_of(sequence):
    """The key_id of a one-combination QKeySequence, or None."""
    if sequence.count() != 1:
        return None
    combination = sequence[0]
    key = combination.key()
    if key in MODIFIER_KEYS:
        return None
    return key_id(key, combination.keyboardModifiers())


def parse(text):
    """A key_id from portable text ('Ctrl+S'), or None."""
    return combo_of(QKeySequence.fromString(str(text).strip(), PORTABLE))


def parse_list(value):
    """Stored keys -> tuple of key_ids; () for '' (unbound); None when nothing
    usable is there (the entry is ignored)."""
    if value is None:
        return None
    if isinstance(value, (list, tuple)):   # a hand-edited INI line with commas reads as a list
        found = [parse(item) for item in value]
        if not value:
            return ()
    else:
        text = str(value).strip()
        if not text:
            return ()
        found = [combo_of(sequence) for sequence in QKeySequence.listFromString(text, PORTABLE)]
    combos = tuple(dict.fromkeys(c for c in found if c is not None))
    return combos or None


def key_text(combo):
    """Portable text of a key_id: 'Ctrl+Shift+O', 'PgUp', '+'."""
    key, modifiers = combo
    return QKeySequence(key | modifiers).toString(PORTABLE)


# Qt's names of the media keys, in plain words where the shortcuts dialog shows them.
KEY_WORDS = {'Toggle Media Play/Pause': 'Play/Pause key', 'Media Play': 'Play key', 'Media Pause': 'Pause key',
             'Media Previous': 'Previous track key', 'Media Next': 'Next track key', 'Media Stop': 'Stop key'}


def shown_key(combo):
    """A key_id as the shortcuts dialog shows it: key_text, the media keys in plain words."""
    text = key_text(combo)
    return KEY_WORDS.get(text, text)


class Keymap:
    """Actions, their default keys and the user's overrides; ``table`` maps each
    key_id to the one action that has it."""

    def __init__(self, actions):
        self.actions = {}
        self.defaults = {}
        for action in actions:
            if action.id in self.actions:
                raise ValueError(f'two actions are named {action.id!r}')
            combos = tuple(parse(text) for text in action.keys)
            if None in combos:
                raise ValueError(f'{action.id}: a default key does not parse: {action.keys}')
            self.actions[action.id] = action
            self.defaults[action.id] = tuple(dict.fromkeys(combos))
        self.labels = {action.label: action.id for action in self.actions.values()}
        self.overrides = {}
        self._build()
        # Defaults that two actions claim (only the first gets the key); tests keep this empty.
        self.clashes = [(key_text(combo), action, owner) for combo, action, owner in self.lost]

    def _build(self):
        """Fixed keys first, then the user's keys, then the other defaults; a key
        already taken is lost (only possible when settings were edited by hand)."""
        stages = ([(i, self.defaults[i]) for i, a in self.actions.items() if a.fixed],
                  [(i, self.overrides[i]) for i in self.actions if i in self.overrides],
                  [(i, self.defaults[i]) for i, a in self.actions.items() if not a.fixed and i not in self.overrides])
        table, bound, lost = {}, {i: [] for i in self.actions}, []
        for stage in stages:
            for action, combos in stage:
                for combo in combos:
                    if combo in table:
                        lost.append((combo, action, table[combo]))
                        continue
                    table[combo] = action
                    bound[action].append(combo)
        self.table, self.bound, self.lost = table, bound, lost

    # -- reading
    def keys(self, action):
        """The key_ids in effect for ``action``, in order (the first is the hint)."""
        return list(self.bound.get(action, ()))

    def text(self, action):
        """The first key of ``action`` as the user reads it (shown_key: the media keys in words), ''
        when it has none. Never parsed back: the settings keep key_text."""
        keys = self.bound.get(action)
        return shown_key(keys[0]) if keys else ''

    def owner(self, combo):
        return self.table.get(combo)

    def changed(self, action):
        return tuple(self.bound[action]) != self.defaults[action]

    def lookup(self, combo, home=False):
        """The Action a key runs now, or None (home page: only home actions)."""
        action = self.actions.get(self.table.get(combo))
        if action is None or (home and not action.home) or (action.when is not None and not action.when()):
            return None
        return action

    # -- settings
    def load(self, settings):
        self.overrides = {}
        settings.beginGroup(PREFIX.rstrip('/'))
        try:
            stored = {name: settings.value(name) for name in settings.childKeys()}
        finally:
            settings.endGroup()
        for name, value in stored.items():
            action = self.actions.get(name)
            combos = parse_list(value) if action is not None and not action.fixed else None
            if combos is not None:
                self.overrides[name] = combos
        self._build()

    def save(self, settings):
        """Only this registry's ids: a newer version's keys/<id> survive."""
        for action in self.actions:
            name = PREFIX + action
            if action in self.overrides:
                settings.setValue(name, '; '.join(key_text(c) for c in self.overrides[action]))
            elif settings.contains(name):
                settings.remove(name)

    # -- changing (the editor asks before it moves a key)
    def _store(self, action, combos):
        """``action``'s keys become ``combos``; equal to the defaults (none of
        them held elsewhere) it is no override at all. _build() follows."""
        combos = tuple(dict.fromkeys(combos))
        if combos == self.defaults[action] and all(self.table.get(c) in (None, action) for c in combos):
            self.overrides.pop(action, None)
        else:
            self.overrides[action] = combos

    def _take(self, taken):
        """Remove {owner: {key_id}} from their owners."""
        for owner, combos in taken.items():
            self._store(owner, [c for c in self.bound[owner] if c not in combos])

    def assign(self, action, combo):
        """Give ``combo`` to ``action``, taking it from its owner; the owner's id or None."""
        owner = self.table.get(combo)
        if self.actions[action].fixed or (owner is not None and self.actions[owner].fixed):
            raise ValueError(f'{key_text(combo)}: fixed')
        if owner == action:
            return owner
        if owner is not None:
            self._take({owner: {combo}})
            self._build()
        self._store(action, [*self.bound[action], combo])
        self._build()
        return owner

    def remove(self, action, combo):
        self._store(action, [c for c in self.bound[action] if c != combo])
        self._build()

    def reset_conflicts(self, action):
        """[(key_id, owner)]: defaults of ``action`` another action has now."""
        return [(c, self.table[c]) for c in self.defaults[action] if self.table.get(c) not in (None, action)]

    def reset(self, action):
        """Back to the defaults, taking them back from other actions."""
        taken = {}
        for combo, owner in self.reset_conflicts(action):
            taken.setdefault(owner, set()).add(combo)
        self._take(taken)
        self.overrides.pop(action, None)
        self._build()

    def reset_all(self):
        self.overrides = {}
        self._build()


def hint_menu(menu, keymap):
    """Context menu entries named like an action ('Open file…', 'A-B loop: Off')
    show the action's first key after a tab, or none when it is unbound."""
    for entry in menu.actions():
        text = entry.text().split('\t')[0]
        action = keymap.labels.get(text.split(': ')[0])
        if action is not None:
            key = keymap.text(action)
            entry.setText(f'{text}\t{key}' if key else text)


# ---------------------------------------------------------------- editor
DIALOG_STYLE = STYLE + f"""
QDialog {{ background: {T.SURFACE_BASE}; }}
QLabel#group {{ color: {T.TEXT_SECONDARY}; font-size: {T.TYPE_CAPTION[0]}px; font-weight: 600; padding: 14px 0 4px 0; }}
QLabel#muted {{ color: {T.TEXT_SECONDARY}; }}
QLabel#fixed {{ color: {T.TEXT_SECONDARY}; padding: 3px 8px; }}
QPushButton#key {{ background: {T.SURFACE_OVERLAY}; border: 1px solid {T.BORDER_CONTROL}; border-radius: 4px; padding: 3px 8px; }}
QPushButton#key:hover, QPushButton#key:focus {{ border-color: {T.ACCENT}; }}
QPushButton#tool {{ padding: 3px; }}
QLineEdit#recorder {{ padding: 3px 8px; border-color: {T.ACCENT}; }}
"""


class KeyRecorder(QLineEdit):
    """Takes one key combination: modifiers alone wait for the key, Esc cancels
    (Esc is fixed), leaving the field cancels."""
    recorded = Signal(object)   # a key_id
    cancelled = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('recorder')
        self.setReadOnly(True)
        self.setPlaceholderText('Press a key…')
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumWidth(130)
        self.done = False

    def event(self, event):
        kind = event.type()
        if kind == QEvent.Type.ShortcutOverride:
            event.accept()   # every key is the recording's: no shortcut or player key fires
            return True
        if kind == QEvent.Type.KeyPress:
            self.keyPressEvent(event)   # Tab included (it would move the focus)
            return True
        if kind == QEvent.Type.KeyRelease:
            if not self.done and event.key() in MODIFIER_FLAGS:
                self._show_held(event.modifiers() & ~MODIFIER_FLAGS[event.key()])
            return True
        return super().event(event)

    def _show_held(self, modifiers):
        """'Ctrl+Shift+…' while only modifiers are held."""
        held = [name for flag, name in MODIFIER_NAMES if modifiers & flag]
        self.setText('+'.join(held) + '+…' if held else '')

    def keyPressEvent(self, event):
        if self.done:
            return
        key, modifiers = typed_key(event), event.modifiers()      # Ctrl + "+" on German records Ctrl++
        if key in MODIFIER_KEYS:   # Windows reports Ctrl's own flag with it, Qt's tests may not
            self._show_held(modifiers | MODIFIER_FLAGS.get(key, M.NoModifier))
            return
        self.done = True
        if key == K.Key_Escape and not key_id(key, modifiers)[1]:
            self.cancelled.emit()
        else:
            self.recorded.emit(key_id(key, modifiers))

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        if not self.done:
            self.done = True
            self.cancelled.emit()


class ShortcutsDialog(QDialog):
    """Keyboard shortcuts: actions by group with their keys. A key button
    removes the key, + records a new one, the reset button restores an
    action's defaults. Every change is saved and applied at once."""

    def __init__(self, keymap, settings, changed=None, parent=None):
        super().__init__(parent)
        self.keymap = keymap
        self.settings = settings
        self.on_change = changed
        self.recording = None    # the action id being recorded
        self.setWindowTitle('Keyboard shortcuts')
        self.setStyleSheet(DIALOG_STYLE)
        self.resize(640, 680)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 16, 20, 16)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText('Filter by action or key')
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(lambda _: self.refresh())
        outer.addWidget(self.filter)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        outer.addWidget(self.scroll, 1)
        # Rows are rebuilt in a new body inside this holder; takeWidget() would
        # make the old body a (hidden) top-level window until it is deleted.
        holder = QWidget()
        self.holder = QVBoxLayout(holder)
        self.holder.setContentsMargins(0, 0, 0, 0)
        self.scroll.setWidget(holder)
        self.body = None
        self.status = QLabel('Click a key to remove it · + adds one · Esc, 0–9 and the media keys are fixed')
        self.status.setObjectName('muted')
        self.status.setWordWrap(True)
        outer.addWidget(self.status)
        buttons = QHBoxLayout()
        outer.addLayout(buttons)
        self.reset_all_button = QPushButton('Reset all')
        self.reset_all_button.clicked.connect(self.reset_all)
        buttons.addWidget(self.reset_all_button)
        buttons.addStretch()
        close = QPushButton('Close')
        close.clicked.connect(self.accept)
        buttons.addWidget(close)
        self.rows = {}   # action id -> row widget (for tests and focus)
        self.refresh()

    # -- view
    def visible_actions(self):
        """{group: [Action]} in GROUPS order, filtered by label, group or key."""
        wanted = self.filter.text().strip().lower()
        groups = {}
        for action in self.keymap.actions.values():
            keys = ' '.join(f'{key_text(c)} {shown_key(c)}' for c in self.keymap.keys(action.id)).lower()
            if wanted and wanted not in action.label.lower() and wanted not in action.group.lower() \
                    and wanted not in keys:
                continue
            groups.setdefault(action.group, []).append(action)
        order = [g for g in GROUPS if g in groups] + [g for g in groups if g not in GROUPS]
        return {g: groups[g] for g in order}

    def refresh(self):
        body = QWidget()
        self.holder.addWidget(body)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 8, 0)
        layout.setSpacing(2)
        self.rows = {}
        self.recorder = None
        for group, actions in self.visible_actions().items():
            title = QLabel(group.upper())
            title.setObjectName('group')
            layout.addWidget(title)
            for action in actions:
                row = self._row(action)
                self.rows[action.id] = row
                layout.addWidget(row)
        if not self.rows:
            empty = QLabel('No action matches.')
            empty.setObjectName('muted')
            layout.addWidget(empty)
        layout.addStretch()
        if self.body is not None:
            self.body.hide()
            self.body.deleteLater()   # a recorder in it may be emitting right now
        self.body = body
        self.reset_all_button.setEnabled(bool(self.keymap.overrides))
        if self.recorder is not None:
            self.recorder.setFocus()

    def _row(self, action):
        row = QWidget()
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(6)
        name = QLabel(action.label)
        name.setMinimumWidth(220)
        line.addWidget(name, 1)
        keys = self.keymap.keys(action.id)
        if action.fixed:
            texts = [shown_key(c) for c in keys]
            shown = f'{texts[0]} … {texts[-1]}' if len(texts) > 3 else ' · '.join(texts)
            fixed = QLabel(f'{shown} · fixed')
            fixed.setObjectName('fixed')
            line.addWidget(fixed)
            return row
        for combo in keys:
            text = shown_key(combo)
            button = QPushButton(f'{text}  ×')
            button.setObjectName('key')
            button.setToolTip(f'Remove {text}')
            button.setAccessibleName(f'Remove {text} from {action.label}')
            button.clicked.connect(lambda _=False, a=action.id, c=combo: self.remove(a, c))
            line.addWidget(button)
        if self.recording == action.id:
            self.recorder = KeyRecorder()
            self.recorder.recorded.connect(lambda combo, a=action.id: self.record(a, combo))
            self.recorder.cancelled.connect(self.cancel)
            line.addWidget(self.recorder)
        else:
            add = QPushButton()
            add.setObjectName('tool')
            add.setIcon(icon('plus'))
            add.setToolTip('Add a key')
            add.setAccessibleName(f'Add a key to {action.label}')
            add.clicked.connect(lambda _=False, a=action.id: self.start(a))
            line.addWidget(add)
        reset = QPushButton()
        reset.setObjectName('tool')
        reset.setIcon(icon('restore'))
        defaults = ', '.join(shown_key(c) for c in self.keymap.defaults[action.id]) or 'none'
        reset.setToolTip(f'Reset to the default ({defaults})')
        reset.setAccessibleName(f'Reset {action.label}')
        reset.clicked.connect(lambda _=False, a=action.id: self.reset(a))
        # Kept in the layout when hidden, so the key buttons do not jump.
        policy = reset.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        reset.setSizePolicy(policy)
        line.addWidget(reset)
        # Only once it has a parent: a parentless widget made visible is a window on the desktop.
        reset.setVisible(self.keymap.changed(action.id))
        return row

    def say(self, text):
        self.status.setText(text)

    def ask(self, text):
        """Yes/No, No by default; tests replace it (a message box is modal and activates)."""
        no = QMessageBox.StandardButton.No
        answer = QMessageBox.question(self, 'Keyboard shortcuts', text, QMessageBox.StandardButton.Yes | no, no)
        return answer == QMessageBox.StandardButton.Yes

    def keyPressEvent(self, event):
        # QDialog sends Enter to a default button, which Qt picks by itself
        # (Reset all): Enter in the filter would reset every key after one more
        # Enter. Enter presses the focused button only.
        if event.key() in (K.Key_Return, K.Key_Enter):
            if isinstance(self.focusWidget(), QPushButton):
                self.focusWidget().click()
            return
        super().keyPressEvent(event)

    def label(self, action):
        return self.keymap.actions[action].label

    # -- changes
    def changed(self):
        self.keymap.save(self.settings)
        if self.on_change is not None:
            self.on_change()
        self.refresh()

    def start(self, action):
        """Show the recorder in ``action``'s row (one at a time)."""
        self.recording = action
        self.say(f'Press the new key for "{self.label(action)}" · Esc cancels')
        self.refresh()

    def cancel(self):
        if self.recording is None:
            return
        self.recording = None
        self.say('No key added')
        # Not inside the recorder's own signal: it is deleted by the refresh.
        QTimer.singleShot(0, self.refresh)

    def record(self, action, combo):
        self.recording = None
        text = shown_key(combo)
        owner = self.keymap.owner(combo)
        if owner == action:
            self.say(f'{text} is already a key of "{self.label(action)}"')
        elif owner is not None and self.keymap.actions[owner].fixed:
            self.say(f'{text} is fixed: {self.label(owner)}')
        elif owner is not None and not self.ask(f'{text} is used by "{self.label(owner)}".\n'
                                                f'Move it to "{self.label(action)}"?'):
            self.say(f'{text} stays with "{self.label(owner)}"')
        else:
            self.keymap.assign(action, combo)
            self.say(f'{text} moved from "{self.label(owner)}" to "{self.label(action)}"' if owner else
                     f'{text}: {self.label(action)}')
            self.changed()
            return
        self.refresh()

    def remove(self, action, combo):
        self.keymap.remove(action, combo)
        self.say(f'{shown_key(combo)} removed from "{self.label(action)}"')
        self.changed()

    def reset(self, action):
        taken = self.keymap.reset_conflicts(action)
        if taken and not self.ask('\n'.join(f'{shown_key(c)} is used by "{self.label(o)}".' for c, o in taken)
                                  + f'\nMove it back to "{self.label(action)}"?'):
            return
        self.keymap.reset(action)
        self.say(f'"{self.label(action)}" has its default keys')
        self.changed()

    def reset_all(self):
        if not self.ask('Reset every action to its default keys?'):
            return
        self.keymap.reset_all()
        self.say('All keys are the defaults')
        self.changed()
