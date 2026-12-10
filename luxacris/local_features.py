# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The Local Player's feature seam (design section 9.1 F1).

Each later feature (refresh rate, tone mapping, discs, queue, shell, view,
previews, audio extras) is a ``Feature`` subclass in its own module, so a
package adds behaviour without editing another package's functions.
``LocalPlayerWindow`` creates one instance of each class in
``feature_classes`` and fans its own hooks out to them, after it has handled
the event itself; by nature the ``before_*`` hooks (``before_unpause``,
``before_pause``, ``before_select_subtitle``), ``load_options`` (the options
of the file about to load) and ``close`` run before the window acts. Every
hook here is a no-op, so a feature overrides only what it uses.

What a feature can reach (all through ``self.window``):
- ``self.window``: the LocalPlayerWindow (its public methods, ``show_text``,
  ``query``, ``loaded``, ``paused``, ``local_path``, ``media_tracks`` ...);
- ``self.backend``: the MpvBackend (``command``, ``command_async``, ``set``);
- ``self.settings``: the window's QSettings (the feature's reserved namespace);
- ``self.library``: the local_library.Library, None until the window's
  ``__init__`` finished (features are created early, inside the base
  ``__init__``, before the settings menu, controls and library exist).
"""
from dataclasses import dataclass
import functools
import os

from PySide6.QtCore import Qt

from . import app_ids

# Where the local player keeps its own files (library.json lives here too).
LOCAL_DATA = app_ids.local_data() / 'Local'

# Block-list anchors for Feature.main_rows() (the list is the overflow button's page,
# design 11.23): rows are inserted there in feature order. They exist even when their
# row does not ('after:speed' and 'after:output' sit after Subtitles; 'after:chapters'
# before Video).
# 'video' puts the row on the Video page instead (design 11.1), in local_ui.VIDEO_ORDER
# for the known pages, else in feature order.
ANCHORS = ('after:subtitles', 'after:chapters', 'after:speed', 'after:output', 'before:display',
           'after:display', 'before:post', 'video')

K, M = Qt.Key, Qt.KeyboardModifier
CTRL, SHIFT, ALT = M.ControlModifier, M.ShiftModifier, M.AltModifier

# F5 reservations (design 9.1): a default key (portable QKeySequence text) or
# QSettings namespace belongs to one package; tests fail when the window or
# another feature takes it. Users may move keys later (design 11.3).
RESERVED_KEYS = {
    'Ctrl+S': 'E', 'Ctrl+Shift+S': 'E',    # screenshot (without subtitles)
    'Alt+S': 'E',                          # screenshots original and processed
    'Shift+L': 'E',                        # A-B loop
    'Shift+S': 'E',                        # second subtitles
    '-': 'E', '=': 'E', '+': 'E',          # subtitle size (symbols match with Shift too, see key_id)
    'Shift+Up': 'E', 'Shift+Down': 'E',    # subtitle position
    'W': 'E',                              # picture size
    'E': 'C',                              # next edition
    'Ctrl+Shift+O': 'D',                   # add to queue
    'End': 'S',                            # go to live (local_addresses, design 11.31)
}
RESERVED_SETTINGS = {
    'display/refresh_': 'A', 'display/tone_': 'A', 'display/hdr_switch': 'A',
    'audio/silence': 'B', 'audio/wait_open': 'B', 'audio/release_paused': 'B', 'audio/night': 'B',
    'audio/volume_max': 'B', 'audio/replaygain': 'B',
    'queue/': 'D', 'library/seasons': 'D', 'shell/': 'D',
    'subtitles/scale': 'E', 'subtitles/position': 'E', 'subtitles/text_': 'E', 'screenshot/': 'E',
    'previews/': 'F',
    'ytdlp/': 'Y',                          # Addresses and yt-dlp (local_ytdlp, design 11.30)
    'addresses/': 'S',                      # request headers, Recent addresses (local_addresses, design 11.31)
}


@functools.lru_cache(maxsize=512)
def _typed_with_altgr(char, layout):
    """VkKeyScanExW: the layout types ``char`` with Ctrl+Alt (AltGr), shift state 6 (with or
    without Shift)."""
    import ctypes
    scan_key = ctypes.windll.user32.VkKeyScanExW
    scan_key.restype, scan_key.argtypes = ctypes.c_short, (ctypes.c_wchar, ctypes.c_void_p)
    scan = scan_key(char, layout)
    if scan == -1:             # the layout has no key for it
        return False
    return (scan >> 8) & 6 == 6


def altgr(char):
    """True when the active keyboard layout types the symbol ``char`` with AltGr ('[' and ']'
    on German and Swiss layouts). Never a digit: no layout needs AltGr for 0-9, and Ctrl+Alt+1
    stays a key of its own. False off Windows. Tests replace it with a stub layout."""
    if os.name != 'nt' or not char or '0' <= char <= '9':
        return False
    try:
        import ctypes
        user32 = ctypes.windll.user32
        user32.GetKeyboardLayout.restype = ctypes.c_void_p
        layout = user32.GetKeyboardLayout(0) or 0
        return _typed_with_altgr(char, layout)
    except (OSError, AttributeError, ValueError):
        return False


@functools.cache
def _user32():
    """user32 with its own function objects (the shared windll's stay as they are), typed once."""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL('user32')
    user32.GetKeyboardLayout.restype = ctypes.c_void_p
    user32.GetKeyboardLayout.argtypes = (wintypes.DWORD,)
    user32.MapVirtualKeyExW.restype = wintypes.UINT
    user32.MapVirtualKeyExW.argtypes = (wintypes.UINT, wintypes.UINT, ctypes.c_void_p)
    user32.ToUnicodeEx.restype = ctypes.c_int
    user32.ToUnicodeEx.argtypes = (wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_ubyte), wintypes.LPWSTR,
                                   ctypes.c_int, wintypes.UINT, ctypes.c_void_p)
    return user32


@functools.lru_cache(maxsize=512)
def _layout_char(vk, shift, layout):
    """ToUnicodeEx: the characters `layout` types for the virtual key `vk` with only Shift (or nothing)
    held, '' for none or a dead key. Flag 4 leaves the keyboard's state (a pending dead key) alone."""
    import ctypes
    user32 = _user32()
    state = (ctypes.c_ubyte * 256)()
    if shift:
        state[0x10] = 0x80                  # VK_SHIFT down
    buffer = ctypes.create_unicode_buffer(8)
    scan = user32.MapVirtualKeyExW(vk, 0, layout)       # MAPVK_VK_TO_VSC
    count = user32.ToUnicodeEx(vk, scan, state, buffer, len(buffer), 4, layout)
    return buffer.value[:count] if count > 0 else ''


def layout_char(vk, shift=False):
    """The character the active keyboard layout types for the Windows virtual key `vk` without Ctrl or Alt
    (with Shift where `shift`): '+' for the German layout's VK_OEM_PLUS. '' for none, a dead key, or off
    Windows. Read-only. Tests replace it with a stub layout."""
    if os.name != 'nt' or not vk:
        return ''
    try:
        layout = _user32().GetKeyboardLayout(0) or 0
        return _layout_char(int(vk), bool(shift), layout)
    except (OSError, AttributeError, ValueError):
        return ''


def typed_key(event):
    """The key of a key press, by the symbol the layout types for it. With Ctrl held, Windows gives some
    keys a control character, and Qt names the key by it: Ctrl + the German layout's main "+" types 0x1D,
    which Qt reports as "]", so Ctrl++ (Audio delay +10 ms) never matched; Ctrl + "-" on Swiss and Nordic
    layouts arrived as "_". For such a press the symbol comes from the key's virtual key without Ctrl
    (layout_char, with Shift where held: Ctrl+Shift+6, 0x1E, is Ctrl+^ on US layouts, as Qt names Ctrl+Shift+1
    Ctrl+!). Letters, digits, dead keys and keys without a symbol (Enter, Tab, Escape) keep Qt's key: Ctrl+O
    is O on a Cyrillic layout too."""
    key, text = event.key(), event.text()
    if len(text) != 1 or ord(text) >= 0x20 or not event.modifiers() & CTRL:
        return key
    char = layout_char(event.nativeVirtualKey(), bool(event.modifiers() & SHIFT))
    if len(char) != 1 or not char.isprintable() or char.isspace() or char.isalnum():
        return key
    return Qt.Key(ord(char))        # Qt's key for a symbol is its code point


def digit_row(event):
    """The digit of a digit-row key pressed alone, with Ctrl or with Alt, as Qt's key, where the layout types
    another character there (AZERTY's & é " ' ( - è _ ç à, Czech's + ě š č ř ...): None for any other key.
    Windows names the key that types a digit, with or without Shift, VK_0 to VK_9 on every layout. The players
    try the typed character first, so a symbol an action takes keeps it (Ctrl + AZERTY's "-" is Ctrl+-); the
    digit acts where nothing does (1 seeks to 10 %, Ctrl+1 opens the Audio block, Alt+1 sets the window to
    100 %). Shift types the digits on those layouts and is Qt's digit already; Ctrl+Alt is AltGr, which types
    symbols there."""
    vk, mods = event.nativeVirtualKey(), event.modifiers()
    if not 0x30 <= vk <= 0x39 or mods & (SHIFT | M.MetaModifier) or (mods & (CTRL | ALT)) == (CTRL | ALT):
        return None
    digit = Qt.Key(Qt.Key.Key_0.value + vk - 0x30)
    return None if event.key() == digit else digit


def key_id(key, modifiers=M.NoModifier):
    """A hashable (int key, int modifiers) without the keypad flag: Qt's
    KeyboardModifier is a plain Flag, and composite flags are not reliable
    dict keys across PySide6 versions. A digit or symbol drops Shift: the
    character already says it was shifted, and which ones need Shift depends
    on the layout ('.' and the digits on AZERTY, '=' on German, '+' on US), so
    '.' and Shift+. are one key. Letters keep it (S and Shift+S differ). AltGr,
    which Qt reports on Windows as Ctrl+Alt, is dropped the same way from a symbol the
    active layout types with AltGr (``altgr``: '[' and ']' are AltGr+8 and AltGr+9 on German
    and Swiss layouts); elsewhere, and on digits, Ctrl+Alt stays (Ctrl+Alt+1 is not 1)."""
    flags = getattr(modifiers, 'value', modifiers) & ~M.KeypadModifier.value
    key = int(key)
    if 0x21 <= key <= 0x7E and not K.Key_A.value <= key <= K.Key_Z.value:
        flags &= ~SHIFT.value
        both = CTRL.value | ALT.value
        if flags & both == both and altgr(chr(key)):
            flags &= ~both
    return key, int(flags)


@dataclass(frozen=True)
class Action:
    """Something a key does (design 11.3), listed in the Keyboard shortcuts
    editor. ``id`` is stable (QSettings keys/<id>), ``label`` unique: a context
    menu entry with the same text shows the action's key (local_keys.hint_menu)."""
    id: str
    label: str
    group: str                 # 'Playback', 'Audio', 'Subtitles', 'Picture', 'Files', 'Window'
    keys: tuple = ()           # default keys, portable text ('Ctrl+S'); the first is the one hints name
    callback: object = None    # called without arguments; a str names a window method
    home: bool = False         # also acts on the home page
    when: object = None        # a callable: the key acts only while it returns True
    fixed: bool = False        # shown, never rebound (Escape, the digit row, media keys)


class Feature:
    """Base class: every hook is a no-op returning the neutral value."""
    PAGES = {}     # settings popup page -> back-row title
    PARENTS = {}   # sub-page -> page Back/Escape returns to (else a top page: Back closes the menu)
    OBSERVE = ()   # mpv properties to observe (delivered to property())

    def __init__(self, window):
        self.window = window

    @property
    def backend(self):
        return self.window.backend

    @property
    def settings(self):
        return self.window.settings

    @property
    def library(self):
        return self.window.library

    # -- startup and files
    def arguments(self):
        """mpv start arguments, appended after the window's own (list of str)."""
        return []

    def load_options(self, entry):
        """loadfile options for the file being opened, applied last (they win).
        ``entry``: the library Entry being resumed (see ``entry.extras``), or None
        for a new file or a reload of the current one."""
        return {}

    def entry_state(self):
        """This feature's per-file state for the library entry's ``extras``
        (JSON-safe, reserved keys only; the whole extras is at most 4 KiB)."""
        return {}

    def restore(self, settings):
        """Read the feature's QSettings; runs at the end of the window's _restore()."""

    # -- UI (the gear menu only: the Local Player has no Advanced window)
    def actions(self):
        """[Action]: what the feature's keys do, with ids unique across the
        player and default keys from RESERVED_KEYS. Keys act while a file is
        open (Action.home: also on the home page); the user can rebind them.
        Read once when the window is built."""
        return []

    def main_rows(self):
        """[(anchor, (name, value, glyph, page))] for the settings popup's block
        list, or its Video page (anchor 'video'); anchor is one of ANCHORS.
        Called whenever the block list or the Video page is built."""
        return []

    def audio_rows(self, menu):
        """Add rows to the Audio page (after the tracks and Night mode) with
        menu.row(); local_volume's Maximum volume, local_replaygain's ReplayGain."""

    def display_rows(self):
        """Rows for the end of the HDR output page, as display_menu's row dicts (both players' gear menus and the
        browser's in-page menu render them); local_hdr's Windows HDR switch."""
        return []

    def fill(self, menu, page):
        """Fill ``page`` of the LocalSettingsMenu ``menu`` (below its back row)
        with menu.row()/toggle_row()/section()/note(); True when handled."""
        return False

    def status_text(self, page):
        """The live status note for ``page`` (menu.status_note), or None."""
        return None

    def context_actions(self, menu):
        """Add actions to the video's context menu (after the window's)."""

    # -- mpv events
    def event(self, message):
        """Every mpv message the window handled (query replies excepted)."""

    # Named by the design; it shadows the builtin only below this line of this
    # class body (the @property uses above, and subclasses, are unaffected).
    def property(self, name, data):
        """An observed property changed (the window's own and OBSERVE)."""

    def file_loaded(self):
        """The file finished loading (after the window's own handling)."""

    def file_closed(self):
        """The file was closed (Ctrl+W) or failed to open."""

    def filter_refused(self, label):
        """mpv refused to put the filter labelled `label` ('@luxacris-…') in its chain: True where it is this
        feature's, which then says why (its row, a message on the picture) and changes nothing else."""
        return False

    def history_cleared(self):
        """Clear viewing history… emptied the library: drop what was kept per video."""

    def opening_note(self):
        """A few words for the message a video opens with (after Resumed at …), or ''."""
        return ''

    def display_changed(self):
        """The output or the display changed (PlayerWindow.display_changed): an output
        format chosen, Windows HDR toggled, another monitor probed."""

    def picture_rate_changed(self):
        """The video's picture rate changed or settled (PlayerWindow.picture_rate)."""

    def up_next_changed(self):
        """What plays after the video changed (PlayerWindow.up_next_changed, read by PlayerWindow.plays_next): Up next
        found or not, its countdown cancelled, the page's answer whether YouTube plays a video next."""

    # -- window and lifetime
    def window_state(self, fullscreen, minimized):
        """The window state changed (full screen, minimized)."""

    def screen_changed(self):
        """The window moved to another monitor, or the page's surface was first placed over the page."""

    def window_shown(self):
        """The window shows (its start included): where PlayerWindow.can_warn says the viewer sees its messages, a
        feature may say one there."""

    def display_noticed(self):
        """Windows reported a display change (each WM_DISPLAYCHANGE, PlayerWindow.display_message), before the
        change settles (display_settled)."""

    def display_settled(self):
        """A display's mode changed and the change settled (PlayerWindow._display_settled): its rate or
        resolution may differ, set by the player, Windows' settings or another program."""

    def hdr_switched(self, device, on):
        """The player turned Windows HDR on or off (`on`) on `device` and Windows took it (local_hdr, through
        PlayerWindow.hdr_switched): a temporary display mode there may be back at the desktop's."""

    def before_unpause(self):
        """Called before any unpause (Space/K, play button, click, media keys).
        True defers it: the feature unpauses later with window.unpause(). Until
        then a toggle (Space/K, click, play button) means pause, and Play waits."""
        return False

    def before_pause(self):
        """Called by window.request_pause(), which every pause path uses (keys,
        media session; features pause through it too): drop a deferred unpause."""

    def before_select_subtitle(self, sid):
        """The window is about to set the main subtitle track ``sid`` (an id or
        'no'); e.g. free it if it is shown as the second subtitles."""

    def close(self):
        """Release everything (display mode, shell registrations, helpers). Called
        once, first in closeEvent or on aboutToQuit; exceptions are logged."""
