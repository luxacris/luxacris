# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Configurable keyboard shortcuts (design 11.3): the registry, overrides, the editor and the hints."""
import pytest
from PySide6.QtCore import QEvent, QSettings, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu, QPushButton

from conftest import background_window
from luxacris import local_features, local_keys
from luxacris.local_disc import DiscsFeature
from luxacris.local_features import key_id
from luxacris.local_keys import Keymap, ShortcutsDialog, key_text, parse, parse_list, window_actions
from luxacris.local_queue import QueueFeature
from luxacris.local_view import ViewFeature
from test_local_player import load, make_window, media, no_display_probe, qapp  # noqa: F401

K, M = Qt.Key, Qt.KeyboardModifier
CTRL, SHIFT, ALT, PAD = M.ControlModifier, M.ShiftModifier, M.AltModifier, M.KeypadModifier
WINDOW_METHODS = ('toggle_pause', '_set_pause', 'play_neighbor', 'seek_relative', 'change_volume', 'toggle_mute',
                  'toggle_fullscreen', 'toggle_theater', 'step_chapter', 'frame_step', 'start_over', 'cycle_audio',
                  'cycle_subtitles', 'toggle_captions', 'nudge_subtitle_delay', 'toggle_compare', 'toggle_info',
                  'seek_percent', 'close_file', 'nudge_audio_delay', 'play_up_next', 'open_file', 'show_source',
                  'open_url', 'change_subtitle_style', 'cycle_secondary')
FEATURE_METHODS = {ViewFeature: ('screenshot', 'ab_loop', 'cycle_mode'),
                   DiscsFeature: ('next_edition',), QueueFeature: ('add_dialog',)}


class Rec:
    """Stands in for the window or a feature: every method call is logged."""

    def __init__(self, log, name, **attributes):
        self._log, self._name = log, name
        self.__dict__.update(attributes)

    def __getattr__(self, method):
        return lambda *args, **kwargs: self._log.append((self._name, method, args + tuple(sorted(kwargs.items()))))


def old_key_action(w, view, disc, queue, key, modifiers, home):
    """key_action before design 11.3 (window, features' keys(), base QShortcuts),
    acting on Rec stand-ins. ``w.up_next`` says whether Up next counts down."""
    modifiers = modifiers & ~PAD
    # The base window's QShortcuts ran before the key filter. One change on purpose since: Ctrl+L
    # opened a file (show_source) and now opens Open URL… (design 11.15).
    shortcut = {(K.Key_F11, M.NoModifier): w.toggle_fullscreen, (K.Key_O, CTRL): w.open_file,
                (K.Key_L, CTRL): w.open_url}.get((key, modifiers))
    if shortcut is not None:
        return shortcut
    # Size and position and the second subtitles are the window's since both players have them
    # (PlayerWindow.change_subtitle_style, cycle_secondary).
    bigger, smaller = (lambda: w.change_subtitle_style('larger')), (lambda: w.change_subtitle_style('smaller'))
    features = {(K.Key_S, CTRL): lambda: view.screenshot(True), (K.Key_S, CTRL | SHIFT): lambda: view.screenshot(False),
                (K.Key_L, SHIFT): view.ab_loop, (K.Key_S, SHIFT): w.cycle_secondary,
                (K.Key_Minus, M.NoModifier): smaller, (K.Key_Equal, M.NoModifier): bigger,
                (K.Key_Plus, M.NoModifier): bigger, (K.Key_Plus, SHIFT): bigger,
                (K.Key_Up, SHIFT): lambda: w.change_subtitle_style('higher'),
                (K.Key_Down, SHIFT): lambda: w.change_subtitle_style('lower'),
                (K.Key_W, M.NoModifier): view.cycle_mode,
                (K.Key_E, M.NoModifier): disc.next_edition, (K.Key_O, CTRL | SHIFT): queue.add_dialog}
    action = features.get((key, modifiers))
    if action is not None and ((key, modifiers) == (K.Key_O, CTRL | SHIFT) or not home):
        return action
    ctrl, shift = modifiers == CTRL, modifiers == SHIFT
    plain = modifiers == M.NoModifier
    if ctrl and key == K.Key_W:
        return w.close_file
    # Changed on purpose since: Ctrl+= / Ctrl+- act on the home page too, on the delay of the device the next file
    # opens on, which its delay page names them for.
    if home and (ctrl or modifiers == (CTRL | SHIFT)) and key in (K.Key_Equal, K.Key_Plus):
        return lambda: w.nudge_audio_delay(10)
    if home and ctrl and key == K.Key_Minus:
        return lambda: w.nudge_audio_delay(-10)
    if home:
        return w.toggle_fullscreen if plain and key == K.Key_F else None
    if shift:
        return {K.Key_P: lambda: w.play_neighbor(-1), K.Key_N: lambda: w.play_neighbor(1)}.get(key)
    if ctrl or modifiers == (CTRL | SHIFT):
        if key in (K.Key_Equal, K.Key_Plus):
            return lambda: w.nudge_audio_delay(10)
        if ctrl:
            return {K.Key_Minus: lambda: w.nudge_audio_delay(-10), K.Key_Left: lambda: w.seek_relative(-60),
                    K.Key_Right: lambda: w.seek_relative(60)}.get(key)
        return None
    if not plain:
        return None
    if K.Key_0 <= key <= K.Key_9:
        return lambda: w.seek_percent((key - K.Key_0) * 10)
    if key == K.Key_N and w.up_next:
        return w.play_up_next
    return {K.Key_Space: w.toggle_pause, K.Key_K: w.toggle_pause,
            K.Key_MediaPlay: lambda: w._set_pause(False), K.Key_MediaPause: lambda: w._set_pause(True),
            K.Key_MediaTogglePlayPause: w.toggle_pause,
            K.Key_MediaPrevious: lambda: w.play_neighbor(-1), K.Key_MediaNext: lambda: w.play_neighbor(1),
            K.Key_Left: lambda: w.seek_relative(-5), K.Key_Right: lambda: w.seek_relative(5),
            K.Key_J: lambda: w.seek_relative(-10), K.Key_L: lambda: w.seek_relative(10),
            K.Key_Up: lambda: w.change_volume(5), K.Key_Down: lambda: w.change_volume(-5),
            K.Key_M: w.toggle_mute, K.Key_F: w.toggle_fullscreen, K.Key_T: w.toggle_theater,
            K.Key_PageUp: lambda: w.step_chapter(-1), K.Key_PageDown: lambda: w.step_chapter(1),
            K.Key_Comma: lambda: w.frame_step(False), K.Key_Period: lambda: w.frame_step(True),
            K.Key_Home: w.start_over, K.Key_A: w.cycle_audio, K.Key_S: w.cycle_subtitles,
            K.Key_C: w.toggle_captions, K.Key_Z: lambda: w.nudge_subtitle_delay(-0.1),
            K.Key_X: lambda: w.nudge_subtitle_delay(0.1), K.Key_B: w.toggle_compare,
            K.Key_I: w.toggle_info}.get(key)


def feature(window, cls):
    return next(f for f in window.features if isinstance(f, cls))


def recording_window(tmp_path, monkeypatch, settings=None):
    """A window whose key targets only log (window, method, args)."""
    window, fake = make_window(tmp_path, monkeypatch, settings)
    log = []
    for name in WINDOW_METHODS:
        monkeypatch.setattr(window, name,
                            lambda *args, n=name, **kwargs: log.append(('w', n, args + tuple(sorted(kwargs.items())))))
    for cls, names in FEATURE_METHODS.items():
        target = feature(window, cls)
        for name in names:
            monkeypatch.setattr(target, name, lambda *args, n=name, c=cls: log.append((c.__name__, n, args)))
    return window, fake, log


# Newer default keys: the speed ([ ] Backspace), Open
# folder (Ctrl+F), the seven menus (Ctrl+1 … Ctrl+7), Always on top (Shift+T) and the window sizes
# (Alt+0 / Alt+1 / Alt+2). test_window_controls.py checks them.
NEW_KEYS = {key_id(K.Key_BracketLeft), key_id(K.Key_BracketRight), key_id(K.Key_Backspace), key_id(K.Key_F, CTRL),
            *(key_id(K.Key_1.value + n, CTRL) for n in range(7)), key_id(K.Key_T, SHIFT),
            *(key_id(K.Key_0.value + n, ALT) for n in range(3)),
            key_id(K.Key_S, ALT),   # screenshots original and processed
            key_id(K.Key_F1)}       # the User guide


# A stub layout that types these symbols with AltGr, as German does (local_features.altgr).
GERMAN = '[]{}@\\|~'.__contains__


def test_ctrl_alt_is_altgr_only_where_the_layout_types_the_symbol_with_it(monkeypatch):
    """Ctrl+Alt+1 is its own key on every layout (no layout needs AltGr for a
    digit), and Ctrl+Alt+[ is [ only where the layout types [ with AltGr."""
    both = CTRL | ALT
    real_altgr = local_features.altgr
    monkeypatch.setattr(local_features, 'altgr', GERMAN)
    assert key_id(K.Key_1, both) != key_id(K.Key_1) and parse('Ctrl+Alt+1') != parse('1')
    assert key_id(K.Key_BracketLeft, both) == key_id(K.Key_BracketLeft)
    assert key_id(K.Key_BracketLeft, CTRL) != key_id(K.Key_BracketLeft)
    with monkeypatch.context() as m:           # this patch only: the conftest guards stay
        m.setattr(local_features, 'altgr', lambda char: False)            # a US layout
        assert key_id(K.Key_BracketLeft, both) != key_id(K.Key_BracketLeft)
    monkeypatch.setattr(local_features, 'altgr', real_altgr)
    assert local_features.altgr('1') is False and local_features.altgr('') is False


# A stub of a layout's characters by virtual key, without Ctrl (local_features.layout_char): German's keys,
# and the "-" key, which types 0x1F with Ctrl on Swiss and Nordic layouts.
GERMAN_CHARS = {(0xBB, False): '+', (0xBB, True): '*', (0xBF, False): '#', (0x4F, False): 'o', (0x0D, False): '\r',
                (0xDD, False): '', (0x51, False): 'й', (0xE2, False): '\u2603', (0x1B, False): '\x1b',
                (0xBD, False): '-', (0x36, False): '6', (0x36, True): '&'}


def key_event(key, modifiers, vk, text):
    """A key press as Windows hands it to Qt: Qt's key, the virtual key and the text the layout typed."""
    return QKeyEvent(QEvent.Type.KeyPress, key, modifiers, 0, vk, 0, text)


@pytest.mark.parametrize('key, modifiers, vk, text, typed', [
    (K.Key_BracketRight, CTRL, 0xBB, '\x1d', K.Key_Plus),        # Ctrl + the German "+": Qt says "]"
    (K.Key_Underscore, CTRL, 0xBD, '\x1f', K.Key_Minus),        # Ctrl + "-" on Swiss and Nordic: Qt says "_"
    (K.Key_6, CTRL | SHIFT, 0x36, '\x1e', K.Key_Ampersand),      # Ctrl+Shift+6 types 0x1E: Shift+6's symbol
    (K.Key_Backslash, CTRL, 0xBF, '\x1c', K.Key_NumberSign),     # Ctrl + the German "#"
    (K.Key_BracketRight, CTRL | ALT, 0xBB, '\x1d', K.Key_Plus),
    (K.Key_O, CTRL, 0x4F, '\x0f', K.Key_O),                      # a letter keeps Qt's key
    (K.Key_Q, CTRL, 0x51, '\x11', K.Key_Q),                      # a Cyrillic layout's letter too
    (K.Key_Return, CTRL, 0x0D, '\r', K.Key_Return),              # no symbol
    (K.Key_Escape, CTRL, 0x1B, '\x1b', K.Key_Escape),            # a control character of its own
    (K.Key_AsciiTilde, CTRL | ALT, 0xBB, '~', K.Key_AsciiTilde),    # AltGr + the German "+" types "~"
    (K.Key_BracketRight, CTRL, 0xDD, '\x1d', K.Key_BracketRight),   # a dead key: nothing typed
    (K.Key_BracketRight, CTRL, 0xE2, '\x1d', K(0x2603)),              # any symbol: its code point
    (K.Key_Equal, CTRL, 0xBB, '', K.Key_Equal),                   # no control character (US Ctrl+=)
    (K.Key_Plus, M.NoModifier, 0xBB, '+', K.Key_Plus),            # without Ctrl
    (K.Key_BracketRight, ALT, 0xBB, '\x1d', K.Key_BracketRight),   # Alt alone types no control character
])
def test_ctrl_and_a_symbol_is_the_symbol_the_layout_types(monkeypatch, key, modifiers, vk, text, typed):
    """With Ctrl held, Windows gives some symbol keys a control character and Qt names the key by it (Ctrl + the
    German main "+" arrives as "]"): the key is the symbol the layout types for its virtual key."""
    qapp()
    monkeypatch.setattr(local_features, 'layout_char', lambda vk, shift=False: GERMAN_CHARS.get((vk, shift), ''))
    assert local_features.typed_key(key_event(key, modifiers, vk, text)) == typed


@pytest.mark.parametrize('key, modifiers, vk, digit', [
    (K.Key_Ampersand, M.NoModifier, 0x31, K.Key_1),          # AZERTY's 1 key
    (K.Key_Agrave, M.NoModifier, 0x30, K.Key_0),             # AZERTY's 0 key
    (K.Key_Ampersand, CTRL, 0x31, K.Key_1),                  # Ctrl + it: Ctrl+1
    (K.Key_Ampersand, ALT, 0x31, K.Key_1),                   # Alt + it: Alt+1 (Windows types "&" with Alt alone)
    (K.Key_Ccedilla, M.NoModifier, 0x39, K.Key_9),           # AZERTY's 9 key
    (K.Key_1, M.NoModifier, 0x31, None),                     # a layout that types the digit
    (K.Key_1, SHIFT, 0x31, None),                            # Shift types the digit on AZERTY
    (K.Key_Ampersand, SHIFT, 0x36, None),                    # US Shift+6 is "&", not the 6 key's digit
    (K.Key_At, CTRL | ALT, 0x30, None),                      # AltGr types a symbol
    (K.Key_Ampersand, M.MetaModifier, 0x31, None),
    (K.Key_Ampersand, M.NoModifier, 0xBA, None),             # off the digit row
    (Qt.Key(0x424), M.NoModifier, 0x41, None),               # a letter key (Russian's Ф on the A key)
    (K.Key_1, M.KeypadModifier, 0x61, None),                 # the keypad's 1 (VK_NUMPAD1) is Qt's 1 already
])
def test_a_digit_row_key_is_its_digit_by_its_place(key, modifiers, vk, digit):
    """local_features.digit_row: Windows names the key that types a digit VK_0 ... VK_9 on every layout; the
    digit of one pressed alone, with Ctrl or with Alt, where the layout typed another character, None
    otherwise."""
    qapp()
    assert local_features.digit_row(key_event(key, modifiers, vk, '')) == digit


def test_the_real_layout_is_read():
    """The real layout read: '' for no key; the A key types a character, and with Shift its capital where the
    layout's letters have case (not Hebrew, Arabic or Thai)."""
    assert local_features.layout_char(0) == ''
    lower, upper = local_features.layout_char(0x41), local_features.layout_char(0x41, True)
    assert lower.isprintable() and upper.isprintable() and len(lower) == len(upper) == 1
    if lower.upper() != lower:
        assert upper == lower.upper()
    assert isinstance(local_features.layout_char(0x41), str) and isinstance(local_features.layout_char(0xBB, True), str)


def test_the_editor_records_ctrl_and_the_symbol(monkeypatch):
    qapp()
    monkeypatch.setattr(local_features, 'layout_char', lambda vk, shift=False: GERMAN_CHARS.get((vk, shift), ''))
    recorder = local_keys.KeyRecorder()
    got = []
    recorder.recorded.connect(got.append)
    recorder.keyPressEvent(key_event(K.Key_BracketRight, CTRL, 0xBB, '\x1d'))
    assert got == [key_id(K.Key_Plus, CTRL)] and key_text(got[0]) == 'Ctrl++'
    recorder.deleteLater()


def test_defaults_reproduce_the_old_key_table(tmp_path, monkeypatch):
    monkeypatch.setattr(local_features, 'altgr', GERMAN)
    window, fake, log = recording_window(tmp_path, monkeypatch)
    view = feature(window, ViewFeature)
    reference = []
    stand_in = lambda name, **kw: Rec(reference, name, **kw)
    old = dict(view=stand_in('ViewFeature'),
               disc=stand_in('DiscsFeature'), queue=stand_in('QueueFeature'))
    mods = (M.NoModifier, SHIFT, CTRL, ALT, CTRL | SHIFT, CTRL | ALT, PAD, CTRL | PAD, SHIFT | PAD, CTRL | SHIFT | PAD)
    checked = 0
    try:
        for home in (True, False):
            monkeypatch.setattr(window, 'home_visible', lambda h=home: h)
            for up_next in (False, True):
                window.up_next_target = object() if up_next else None
                w = stand_in('w', up_next=up_next)
                for key in K:
                    for mod in mods:
                        # Two changes on purpose: a digit or symbol ignores Shift (layouts differ
                        # in which need it), so Shift+. acts as '.' did, and AltGr (Ctrl+Alt) on a
                        # symbol the layout types with it ([ and ] are AltGr+8 /
                        # AltGr+9 on German layouts; the stub layout below).
                        symbol = 0x21 <= key.value <= 0x7E and not K.Key_A.value <= key.value <= K.Key_Z.value
                        if key_id(key, mod) in NEW_KEYS:
                            continue
                        plain = mod.value & ~SHIFT.value
                        if plain & (CTRL | ALT).value == (CTRL | ALT).value and symbol and GERMAN(chr(key.value)):
                            plain &= ~(CTRL | ALT).value
                        before = old_key_action(w, key=key, modifiers=M(plain) if symbol else mod, home=home,
                                                **old)
                        after = window.key_action(key, mod)
                        assert (before is None) == (after is None), (key, mod, home, up_next)
                        if before is None:
                            continue
                        reference.clear()
                        log.clear()
                        before()
                        after()
                        assert log == reference, (key, mod, home, up_next)
                        checked += 1
        assert checked > 150
    finally:
        window.up_next_target = None
        window.close()


def test_key_text_parsing_and_the_plus_rule():
    qapp()
    assert parse('Ctrl+Shift+O') == key_id(K.Key_O, CTRL | SHIFT) and key_text(parse('ctrl+shift+o')) == 'Ctrl+Shift+O'
    assert parse('Shift++') == parse('+') == key_id(K.Key_Plus, SHIFT | PAD) and key_text(parse('Shift++')) == '+'
    assert parse('Num+5') == parse('5') and parse('PgUp') == key_id(K.Key_PageUp)
    # Shift is part of a symbol or digit (AZERTY '.', German '='), not of a letter.
    assert key_id(K.Key_Period, SHIFT) == parse('.') and key_id(K.Key_Equal, CTRL | SHIFT) == parse('Ctrl+=')
    assert key_id(K.Key_1, SHIFT) == parse('1') and key_id(K.Key_S, SHIFT) == parse('Shift+S') != parse('S')
    assert parse('Foo') is None and parse('Ctrl+K, Ctrl+C') is None and parse('') is None and parse('Ctrl') is None
    assert parse_list('Ctrl+;; F12') == (parse('Ctrl+;'), parse('F12'))
    assert parse_list('') == () and parse_list([]) == () and parse_list(None) is None
    assert parse_list('Garbage; Ctrl+K, Ctrl+C') is None and parse_list(['Ctrl+O', 'nope']) == (parse('Ctrl+O'),)
    # The shortcuts dialog writes the media keys in plain words, every other key as key_text does.
    assert local_keys.shown_key(parse('Media Play')) == 'Play key'
    assert local_keys.shown_key(parse('Media Next')) == 'Next track key'
    assert local_keys.shown_key(parse('K')) == 'K' and local_keys.shown_key(parse('Shift+N')) == 'Shift+N'


def test_registry_ids_labels_groups_and_fixed_keys(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        keymap = window.keymap
        actions = list(keymap.actions.values())
        assert len({a.label for a in actions}) == len(actions) and not keymap.clashes
        assert {a.group for a in actions} <= set(local_keys.GROUPS)
        fixed = {a.id for a in actions if a.fixed}
        assert fixed == {'escape', 'seek_percent', 'media_toggle', 'media_play', 'media_pause', 'media_previous',
                         'media_next'}
        assert [key_text(c) for c in keymap.keys('seek_percent')] == list('0123456789')
        assert keymap.text('pause') == 'K' and keymap.text('audio_later') == 'Ctrl+='
        assert {a.id for a in actions if a.home} == {'open_file', 'open_folder', 'open_url', 'close_file', 'undo_remove',
                                                     'fullscreen', 'audio_later', 'audio_earlier',
                                                     'shortcuts', 'user_guide', 'escape', 'add_to_queue', 'on_top',
                                                     *(f'menu_{page}' for page in ('audio', 'subtitles', 'queue',
                                                                                  'video', 'display', 'post',
                                                                                  'copy'))}
        with pytest.raises(ValueError):
            Keymap([*window_actions(window), window_actions(window)[0]])
        with pytest.raises(ValueError):
            keymap.assign('mute', parse('Esc'))
        with pytest.raises(ValueError):
            keymap.assign('media_play', parse('F2'))
    finally:
        window.close()


def test_overrides_load_apply_and_save(tmp_path, monkeypatch, media):
    folder, files = media
    settings = {'keys/screenshot': 'Ctrl+P; F12', 'keys/mute': '', 'keys/nope': 'X', 'keys/pause': 'Garbage+Key',
                'keys/escape': 'F1', 'keys/back_5': 'Ctrl+K, Ctrl+C', 'keys/info': 'K', 'keys/fullscreen': 'Shift++'}
    window, fake, log = recording_window(tmp_path, monkeypatch, settings)
    try:
        load(window, fake, files['Ep 1.mkv'])
        keymap = window.keymap
        press = lambda key, mods=M.NoModifier: (log.clear(), window.key_action(key, mods)(), list(log))[-1]
        assert press(K.Key_P, CTRL) == press(K.Key_F12) == [('ViewFeature', 'screenshot', (True,))]
        assert window.key_action(K.Key_S, CTRL) is None                     # moved away from Ctrl+S
        assert window.key_action(K.Key_M, M.NoModifier) is None and keymap.keys('mute') == []   # '' unbinds
        assert press(K.Key_Space) == [('w', 'toggle_pause', ())]            # unparsable: the defaults
        assert keymap.text('back_5') == 'Left' and keymap.keys('escape') == [parse('Esc')]
        # A user's key wins over another action's default: K now toggles the info overlay.
        assert press(K.Key_K) == [('w', 'toggle_info', ())] and keymap.text('pause') == 'Space'
        assert press(K.Key_Plus, SHIFT) == [('w', 'toggle_fullscreen', ())]  # Shift++ is '+'
        assert keymap.text('subtitles_larger') == '='
        assert not keymap.clashes and set(keymap.overrides) == {'screenshot', 'mute', 'info', 'fullscreen'}
        keymap.save(window.settings)
        values = window.settings
        assert values.value('keys/screenshot') == 'Ctrl+P; F12' and values.value('keys/mute') == ''
        assert values.value('keys/fullscreen') == '+' and values.value('keys/nope') == 'X'   # unknown ids stay
        assert not values.contains('keys/pause') and not values.contains('keys/escape')
        # The tooltips name the key in effect; an unbound action names none.
        assert window.mute.toolTip() == 'Mute' and window.info_button.toolTip() == 'Playback info (K)'
        assert window.play.toolTip() in ('Play (Space)', 'Pause (Space)')
        assert window.fullscreen_button.toolTip() == 'Full screen (+)'
    finally:
        window.close()
    reread = QSettings(str(tmp_path / 'local.ini'), QSettings.Format.IniFormat)
    again = Keymap(window_actions(window))
    again.load(reread)
    assert again.keys('screenshot') == [] and again.keys('mute') == [] and again.text('info') == 'K'


def test_assign_moves_and_reset_takes_back(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        keymap = window.keymap
        assert keymap.assign('mute', parse('Ctrl+S')) == 'screenshot'
        assert keymap.keys('mute') == [parse('M'), parse('Ctrl+S')] and keymap.keys('screenshot') == []
        assert keymap.changed('mute') and keymap.changed('screenshot')
        assert keymap.reset_conflicts('screenshot') == [(parse('Ctrl+S'), 'mute')]
        keymap.reset('screenshot')
        assert keymap.text('screenshot') == 'Ctrl+S' and keymap.keys('mute') == [parse('M')]
        assert keymap.overrides == {}   # back to the defaults: nothing stored
        keymap.assign('pause', parse('F2'))
        keymap.remove('pause', parse('K'))
        assert [key_text(c) for c in keymap.keys('pause')] == ['Space', 'F2']
        keymap.remove('pause', parse('F2'))
        keymap.assign('pause', parse('K'))
        assert keymap.overrides == {'pause': (parse('Space'), parse('K'))}   # the order is the user's
        keymap.reset_all()
        assert keymap.overrides == {} and keymap.text('pause') == 'K'
    finally:
        window.close()


def test_home_page_keeps_its_list_keys(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch, {'keys/fullscreen': 'Up; Ctrl+Up', 'keys/open_folder': 'Ctrl+D'})
    try:
        assert window.home_visible()
        assert window.key_action(K.Key_Up, M.NoModifier) is None             # the list's
        assert window.key_action(K.Key_Up, CTRL).__func__ is type(window).toggle_fullscreen
        assert window.key_action(K.Key_D, CTRL).__func__ is type(window).open_folder
        assert window.key_action(K.Key_O, CTRL).__func__ is type(window).open_file
        assert window.key_action(K.Key_F11, M.NoModifier) is None             # moved by the user
        assert window.key_action(K.Key_Escape, M.NoModifier) is None          # a QShortcut
    finally:
        window.close()


def test_context_menus_follow_the_bindings(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    shown = []
    monkeypatch.setattr(window, 'show_shortcuts', lambda: shown.append(True))

    def texts(menu):
        return [a.text() for a in menu.actions() if a.text()]

    try:
        load(window, fake, files['Ep 1.mkv'])
        menu = QMenu(window)
        window.context_actions(menu)
        items = texts(menu)
        for expected in ('Open file…\tCtrl+O', 'Close file\tCtrl+W', 'Playback info\tI', 'Keyboard shortcuts…',
                         'Screenshot\tCtrl+S', 'Screenshot without subtitles\tCtrl+Shift+S', 'A-B loop: Off\tShift+L',
                         'Add to playlist…\tCtrl+Shift+O', 'Open folder…\tCtrl+F'):
            assert expected in items, expected
        next(a for a in menu.actions() if a.text() == 'Keyboard shortcuts…').trigger()
        assert shown == [True]
        menu.deleteLater()
        keymap = window.keymap
        keymap.assign('open_file', parse('F3'))
        keymap.remove('open_file', parse('Ctrl+O'))
        keymap.remove('screenshot', parse('Ctrl+S'))
        keymap.assign('ab_loop', parse('Ctrl+Shift+S'))     # taken from the screenshot without subtitles
        keymap.remove('ab_loop', parse('Shift+L'))
        keymap.remove('open_folder', parse('Ctrl+F'))
        keymap.assign('open_folder', parse('Ctrl+Shift+F'))
        window.keys_changed()
        menu = QMenu(window)
        window.context_actions(menu)
        items = texts(menu)
        for expected in ('Open file…\tF3', 'Screenshot', 'Screenshot without subtitles', 'A-B loop: Off\tCtrl+Shift+S',
                         'Open folder…\tCtrl+Shift+F'):
            assert expected in items, expected
        menu.deleteLater()
        window.close_file()
        home = window.home.context_menu()
        window.home_menu(home)
        assert texts(home)[0] == 'Open file…\tF3' and texts(home)[-3:] == ['Keyboard shortcuts…', 'User guide\tF1', 'About…']
        assert window.home.open_button.text() == 'Open file…' and window.home.open_button.toolTip() == 'Open file… (F3)'
        keymap.remove('open_file', parse('F3'))
        window.keys_changed()
        assert window.home.open_button.toolTip() == 'Open file…'
        home = window.home.context_menu()
        window.home_menu(home)
        assert texts(home)[0] == 'Open file…'
    finally:
        window.close()


def test_osd_and_notes_name_the_key_in_effect(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch, {'keys/up_next_now': 'Ctrl+N', 'keys/ab_loop': ''})
    try:
        load(window, fake, files['Ep 1.mkv'])
        window._event({'event': 'property-change', 'name': 'eof-reached', 'data': True})
        card = window.up_next_card
        assert (card.now_button.text(), card.cancel_button.text()) == ('Play now (Ctrl+N)', 'Cancel (Esc)')
        window.keymap.assign('up_next_now', parse('Ctrl+M'))      # changed while it counts: the card follows
        window.keymap.remove('up_next_now', parse('Ctrl+N'))
        window.keys_changed()
        assert card.now_button.text() == card.now_button.accessibleName() == 'Play now (Ctrl+M)'
        window._cancel_up_next(quiet=True)
        window.loaded = True
        window.position = 10.0
        feature(window, ViewFeature).ab_loop()
        assert fake.named('show-text')[-1][1] == 'Loop start A: 0:10.000 · A-B loop: set B'
        assert window.next_button.toolTip() == 'Next: Ep 2.mkv (Shift+N)'
    finally:
        window.close()


def dialog_for(window, monkeypatch, answers=()):
    answers = list(answers)
    asked = []
    dialog = window.shortcuts_dialog()
    monkeypatch.setattr(dialog, 'ask', lambda text: asked.append(text) or answers.pop(0))
    return dialog, asked


def button(dialog, name):
    """A button of the dialog's current rows (a refresh hides the old ones)."""
    return next(b for b in dialog.findChildren(QPushButton) if b.accessibleName() == name and b.isVisibleTo(dialog))


def test_editor_records_moves_and_resets_without_being_shown(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        dialog, asked = dialog_for(window, monkeypatch, [False, True, True, True])
        assert not dialog.isVisible() and dialog.styleSheet().startswith(local_keys.STYLE)
        assert set(dialog.rows) == set(window.keymap.actions)
        assert window.mute.toolTip() == 'Mute (M)'
        # Recording: modifiers alone wait, then the combination is taken.
        button(dialog, 'Add a key to Mute').click()
        recorder = dialog.recorder
        assert recorder is not None and dialog.recording == 'mute'
        QTest.keyPress(recorder, K.Key_Control, CTRL)
        assert recorder.text() == 'Ctrl+…' and dialog.recording == 'mute'
        QTest.keyRelease(recorder, K.Key_Control, M.NoModifier)
        assert recorder.text() == '' and dialog.recording == 'mute'
        QTest.keyClick(recorder, K.Key_S, CTRL)          # Screenshot's: asked, declined
        assert 'Ctrl+S is used by "Screenshot"' in asked[-1] and window.keymap.text('screenshot') == 'Ctrl+S'
        assert dialog.recorder is None and dialog.recording is None
        button(dialog, 'Add a key to Mute').click()
        QTest.keyClick(dialog.recorder, K.Key_S, CTRL)   # accepted: moved, saved and applied at once
        assert window.keymap.owner(parse('Ctrl+S')) == 'mute' and window.keymap.keys('screenshot') == []
        assert window.settings.value('keys/mute') == 'M; Ctrl+S' and window.settings.value('keys/screenshot') == ''
        assert 'moved from "Screenshot"' in dialog.status.text()
        # A fixed key is refused, Esc cancels.
        button(dialog, 'Add a key to Mute').click()
        QTest.keyClick(dialog.recorder, K.Key_5)
        assert dialog.status.text() == '5 is fixed: Jump to 0 %, 10 % … 90 %' and len(asked) == 2
        button(dialog, 'Add a key to Mute').click()
        QTest.keyClick(dialog.recorder, K.Key_MediaNext)
        assert dialog.status.text() == 'Next track key is fixed: Next file (media key)' and len(asked) == 2
        button(dialog, 'Add a key to Mute').click()
        QTest.keyClick(dialog.recorder, K.Key_Escape)
        QApplication.processEvents()
        assert dialog.recording is None and window.keymap.keys('mute') == [parse('M'), parse('Ctrl+S')]
        # Removing the first key: the tooltip names the next one.
        button(dialog, 'Remove M from Mute').click()
        assert window.mute.toolTip() == 'Mute (Ctrl+S)' and window.settings.value('keys/mute') == 'Ctrl+S'
        # Reset one takes Ctrl+S back (asked), reset all (asked).
        button(dialog, 'Reset Screenshot').click()
        assert 'Ctrl+S is used by "Mute"' in asked[-1] and window.keymap.text('screenshot') == 'Ctrl+S'
        assert window.mute.toolTip() == 'Mute' and window.settings.value('keys/mute') == ''
        dialog.reset_all_button.click()
        assert window.keymap.overrides == {} and not window.settings.contains('keys/mute')
        assert window.mute.toolTip() == 'Mute (M)' and len(asked) == 4
        assert not dialog.reset_all_button.isEnabled()
    finally:
        window.close()


def test_a_recorded_media_key_is_written_in_words_everywhere(tmp_path, monkeypatch):
    """The Stop key, the one media key an action can take: the dialog's button and its removal, the
    tooltips and every key text write it in words; the settings keep Qt's name."""
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        dialog, asked = dialog_for(window, monkeypatch)
        button(dialog, 'Add a key to Mute').click()
        QTest.keyClick(dialog.recorder, K.Key_MediaStop)
        assert window.keymap.keys('mute') == [parse('M'), parse('Media Stop')]
        stop = button(dialog, 'Remove Stop key from Mute')
        assert stop.text() == 'Stop key  ×' and stop.toolTip() == 'Remove Stop key'
        button(dialog, 'Remove M from Mute').click()
        assert window.keymap.text('mute') == 'Stop key' and window.key_text('mute') == 'Stop key'
        assert window.mute.toolTip() == 'Mute (Stop key)'
        assert window.settings.value('keys/mute') == 'Media Stop'
        button(dialog, 'Remove Stop key from Mute').click()
        assert dialog.status.text() == 'Stop key removed from "Mute"' and asked == []
    finally:
        window.close()


def test_editor_filter_and_fixed_rows(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        dialog, asked = dialog_for(window, monkeypatch)
        dialog.filter.setText('screenshot')
        assert set(dialog.rows) == {'screenshot', 'screenshot_plain', 'screenshot_pair'}
        dialog.filter.setText('ctrl+w')
        assert set(dialog.rows) == {'close_file'}
        dialog.filter.setText('zzz')
        assert dialog.rows == {}
        dialog.filter.setText('')
        fixed = dialog.rows['seek_percent']
        assert [b for b in fixed.findChildren(QPushButton)] == []   # nothing to change
        texts = [w.text() for w in fixed.findChildren(local_keys.QLabel)]
        assert '0 … 9 · fixed' in texts
        texts = [w.text() for w in dialog.rows['media_toggle'].findChildren(local_keys.QLabel)]
        assert 'Play/Pause key · fixed' in texts and not any('Toggle Media' in t for t in texts)
        dialog.filter.setText('next track key')
        assert set(dialog.rows) == {'media_next'}
        dialog.filter.setText('media next')
        assert set(dialog.rows) == {'media_next'}
        dialog.filter.setText('')
    finally:
        window.close()


def test_editor_shown_off_screen_without_activation(tmp_path, monkeypatch):
    """The dialog shown for real: off-screen, not activated, keys sent to the recorder."""
    app = qapp()
    window, fake = make_window(tmp_path, monkeypatch)
    dialog = ShortcutsDialog(window.keymap, window.settings, window.keys_changed, window)
    background_window(dialog)
    try:
        dialog.show()
        app.processEvents()
        assert dialog.isVisible() and not dialog.isActiveWindow() and dialog.x() < -5000
        dialog.start('theater')
        QTest.keyClick(dialog.recorder, K.Key_F9)
        assert window.keymap.keys('theater') == [parse('T'), parse('F9')]
    finally:
        dialog.close()
        dialog.deleteLater()
        window.close()


def test_hints_name_the_users_keys_from_the_start(tmp_path, monkeypatch, media):
    """Keys rebound in an earlier session: the home page's Open button, the
    Compare row and the delay and screenshot notes name them at once."""
    from PySide6.QtWidgets import QLabel
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch, {'keys/open_file': 'F3', 'keys/compare': 'V',
                                                       'keys/subtitles_earlier': '', 'keys/audio_later': 'Ctrl+]',
                                                       'keys/screenshot_plain': ''})
    menu = window.settings_menu
    labels = lambda: [w.text() for w in menu.body.findChildren(QLabel)]  # noqa: E731
    try:
        assert window.home.open_button.toolTip() == 'Open file… (F3)'
        load(window, fake, files['Ep 1.mkv'])
        menu.options('post')
        assert 'Compare original off V' in [b.accessibleName() for b in menu.page_widgets(QPushButton)]
        menu.options('sub_delay')
        assert any(text.startswith('Now ') and text.endswith(' · X: 100 ms') for text in labels()), labels()
        menu.options('delay')
        assert any(text.startswith('This file · ') and text.endswith(' · Ctrl+− / Ctrl+]') for text in labels()), labels()
        menu.options('screenshots')
        assert any('Ctrl+S saves it with subtitles.' in text for text in labels()), labels()
    finally:
        menu.hide()
        window.close()


def test_enter_in_the_editor_never_resets_every_key(tmp_path, monkeypatch):
    """Enter in the filter used to reach QDialog's default button (Reset all)."""
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        dialog = window.shortcuts_dialog()
        asked = []
        monkeypatch.setattr(dialog, 'ask', lambda text: asked.append(text) or True)
        window.keymap.assign('mute', parse('F9'))
        dialog.refresh()
        QTest.keyClick(dialog.filter, Qt.Key.Key_Return)
        QTest.keyClick(dialog, Qt.Key.Key_Enter)
        assert asked == [] and parse('F9') in window.keymap.keys('mute')
    finally:
        window.close()
