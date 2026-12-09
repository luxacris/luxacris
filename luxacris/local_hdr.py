# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Windows HDR turned on for HDR video.

A feature of both players' windows: the Local Player's and the YouTube player's, in its own window and
shown in the page (PlayerWindow._build_extra). On by default (`display/hdr_switch`, one choice for both
players: settings_check.PlayerSettings, read again at each video; DEFAULT where nothing is saved, a saved
off stays off), a row on the HDR output page (display_rows, rendered by both gear menus and the browser's
in-page menu; its change goes through set_display_setup). When an HDR video plays and Windows HDR is off
on the window's display, and Windows says the display has an HDR mode, the player turns it on
(display_hdr.HdrApi); never for the preparation's calibration clips, which are not the viewer's video
(LocalPlayerWindow.calibrating), nor for the paused video the YouTube player keeps once the page plays
it again (PlayerWindow.park). The decision is the open video's own (its frames, or its header's
prediction), never the video's before it: while a video opens nothing changes but the output format
set to SDR. Shown in the page, the
display is the one the page's surface is placed on (PlayerWindow.picture_placed): nothing is turned on
before its first placement. It turns it off again when:

- an SDR video loads, or the output format is set to SDR;
- the video reaches its end and nothing plays next (PlayerWindow.plays_next: the local player's Up
  next, its countdown or an open on its way, the file it finds or opens included; or the video YouTube
  plays next, as the page says: from the end until it says, it counts as next; nothing next, its
  countdown cancelled, a page with no video or waiting for the viewer, is the end). An end only carries
  a held switch forward: it never turns one on; once let go, the next video's own picture, or a seek
  back into this one, decides;
- the file is closed or given back to the page's own player, the window moves to another display, the
  setting is turned off (in either player), the window closes or the app quits (Feature.close), and atexit;
- the player crashed or was killed: the display's marker (marker_for, written
  before the switch) lets the C# launcher (either player's) turn it off once the core has
  exited, and the next start of either player restores a marker left by a player that no
  longer runs, but only one written since Windows last started: a marker from
  before a restart (a power loss, a run from source that crashed) switches nothing, since HDR may
  have been turned on by hand since (left_on): the first window of either player that shows where
  the viewer sees its messages says so and drops it (window_shown, PlayerWindow.can_warn).

It never turns HDR off that it did not turn on: Windows HDR that was already on
stays on; once the switch is confirmed (HDR read back on), HDR found off again
means the user turned it off in Windows: the player lets go (no switch back on
for that file) and drops its marker. One window at a time per display, whichever
player it is: a marker of another running player blocks a switch there. When the setting
cannot act the row says why (off means off); every switch, restore, refusal
and reason is a `Player: Windows HDR …` line in the Playback log. Each On or
Off request Windows took is told to the window (PlayerWindow.hdr_switched):
turning HDR on can put a refresh rate the player switched back to the desktop's
(seen on a TV), so local_refresh reads the display's mode again.

Tests never switch: tests/conftest.py replaces SYSTEM with a fake (whose
AssertionError is never swallowed here) and makes the real HdrApi.set_hdr fail
unless LUXACRIS_REFRESH_TESTS=1 (the real-display check: docs/dev/testing.md).
"""
import atexit
from dataclasses import dataclass
import logging
import os
from pathlib import Path
import re

from PySide6.QtCore import QTimer

from . import display_hdr
from .picture_status import Reason, switch_value
from .display_mode import clear_marker, owner_running, read_marker, write_marker
from .local_features import LOCAL_DATA, Feature

log = logging.getLogger(__name__)

SYSTEM = display_hdr.SYSTEM
# The markers' base name: one file per display beside it (hdr-restore-DISPLAY1.json).
# LUXACRIS_HDR_MARKER moves it (tests; the C# launcher reads the same variable).
MARKER = Path(os.environ.get('LUXACRIS_HDR_MARKER') or LOCAL_DATA / 'hdr-restore.json')
SETTING = 'display/hdr_switch'
DEFAULT = 'on'              # where nothing is saved; a saved 'off' stays off
# After a switch the output follows Windows HDR (DisplayIntegration.reprobe) at these times, until the
# probe reads the new state: Windows takes about a second, a TV up to 5 s.
FOLLOW_AT_MS = (2000, 4000, 7000)
FOLLOW_MS = FOLLOW_AT_MS[0]
BOOT_SLACK = 5.0            # seconds: the boot time read from the tick count may be this far off
TITLE = 'Turn on Windows HDR for HDR video'
OFF_WINDOWS = Reason('The player turns Windows HDR on and off only on Windows.', 'Windows only')
LEFT_ON = ('Windows HDR may have been left on by the player before Windows restarted or you signed out · '
           'Settings > Display > Use HDR turns it off')
TAKEN_OVER = 'turned off in Windows: not turned on again for this video'
NOTE = ('When an HDR video plays and Windows HDR is off on this display, it is turned on, and off again when the '
        'video ends or you close it. Many TVs show a black screen for a moment while they switch.')

_ACTIVE = {}                # id(feature) -> feature holding a switch (for atexit)
_EXIT_HOOKED = False


@dataclass
class Switch:
    api: object
    marker: Path
    device: str
    confirmed: bool = False  # HDR read back on after the switch


def saved(settings):
    """The setting in `settings`: True for on; DEFAULT where nothing or neither word is saved."""
    value = settings.value(SETTING, DEFAULT)
    return (value if value in ('on', 'off') else DEFAULT) == 'on'


def feature_of(window):
    """The window's switch (both players' windows have one)."""
    return next(feature for feature in window.features if isinstance(feature, HdrSwitchFeature))


def marker_for(device):
    """The marker file of one display, beside MARKER."""
    tag = re.sub(r'[^A-Za-z0-9]+', '', str(device).rsplit('\\', 1)[-1]) or 'display'
    base = Path(MARKER)
    return base.with_name(f'{base.stem}-{tag}{base.suffix}')


def markers():
    base = Path(MARKER)
    try:
        return sorted(base.parent.glob(f'{base.stem}-*{base.suffix}'))
    except OSError:
        return []


def this_boot(marker, boot=None, session=None):
    """True when the marker was written since Windows last started (its switch can
    still be in force) and in this logon session; False for an older one or one without a
    time. "Started" is a full boot: fast startup hibernates the kernel, so the tick count
    goes on across that shutdown, but the logon after it is a new session. A clock set
    forward by more than BOOT_SLACK since the marker makes it look older: HDR stays as it is,
    with the message (the safe direction)."""
    written = marker.get('written')
    boot = display_hdr.boot_time() if boot is None else boot
    session = display_hdr.logon_session() if session is None else session
    if session is None or marker.get('session') != session:
        return False           # not readable now: the safe way (HDR stays, the message says so)
    return (isinstance(written, (int, float)) and not isinstance(written, bool) and boot is not None
            and written >= boot - BOOT_SLACK)


def _guarded(what, function, *args, default=None):
    try:
        return function(*args)
    except AssertionError:      # a test reached the real API (conftest's NoHdrSwitch): fail it
        raise
    except Exception:
        log.exception('%s failed', what)
        return default


def undo(switch):
    """Windows HDR off again (api + marker only: safe at exit, no Qt). True on
    success, or when HDR is already off (someone turned it off since)."""
    return _undo(switch)[0]


def _undo(switch):
    """undo's success, and whether it sent the Off request and Windows took it (HDR read on, or not read)."""
    state = _guarded('reading the Windows HDR state', switch.api.state, switch.device)
    if state is not None and state.enabled is False:
        ok, sent = True, False
    else:
        ok = sent = bool(_guarded('turning Windows HDR off', switch.api.set_hdr, switch.device, False, default=False))
    if ok:
        _drop_marker(switch.marker)
    return ok, sent


def _drop_marker(path):
    marker = read_marker(path)
    if marker is None or marker.get('pid') == os.getpid():
        clear_marker(path)


def restore_stale(api):
    """At start: undo what a player that no longer runs left on. Returns the restored devices;
    a marker older than this boot switches nothing (left_on)."""
    restored = []
    for path in markers():
        marker = read_marker(path)
        if marker is None:
            clear_marker(path)                  # unreadable: nothing to restore from
            continue
        if owner_running(marker) or not this_boot(marker):
            continue                            # its player still runs (its own to undo), or left_on's
        device = marker['device']
        if _guarded('restoring Windows HDR', api.restore, device, default=False):
            clear_marker(path)
            log.warning('turned off Windows HDR on %s, left on by an earlier session', device)
            restored.append(device)
    return restored


def left_on():
    """{device: marker path} of markers from an earlier Windows start or sign-in whose player no longer runs:
    Windows HDR may have been left on there. One notice for both players: the first window the viewer
    sees says it and drops them (HdrSwitchFeature.window_shown)."""
    left = {}
    for path in markers():
        marker = read_marker(path)
        if marker is not None and not owner_running(marker) and not this_boot(marker):
            left[marker['device']] = path
    return left


def restore_all():
    """atexit: undo what an unclosed window still holds."""
    for feature in list(_ACTIVE.values()):
        switch, feature.switched = feature.switched, None
        for held in ([switch] if switch is not None else []) + feature.pending:
            undo(held)
        feature.pending = []
    _ACTIVE.clear()


def _hook_exit():
    global _EXIT_HOOKED
    if not _EXIT_HOOKED:
        _EXIT_HOOKED = True
        atexit.register(restore_all)


class HdrSwitchFeature(Feature):
    OBSERVE = ('video-params',)     # the decoded frames say SDR or HDR (DisplayIntegration.kind)

    def __init__(self, window):
        super().__init__(window)
        self.enabled = False
        self.switched = None        # Switch while the player holds Windows HDR on
        self.pending = []           # switches whose restore failed: tried again at close and exit
        self.refused = set()        # devices where Windows refused the switch (this session)
        self.taken_over = None      # the file whose HDR the user turned off in Windows
        self.why = ''               # why nothing is switched now (the row's value)
        self._said = ''             # the last reason in the Playback log
        self.closed = False         # Feature.close ran: nothing turns HDR on any more
        self._follow = 0            # the follow-up re-probes in force (a newer switch ends older ones)

    @property
    def ended(self):
        """At the end of the video with nothing playing next: what plays next (PlayerWindow.plays_next: the local
        player's Up next or an open on its way, the video YouTube plays next) keeps HDR for that video's own frames."""
        window = self.window
        return window.display.at_end and window.loaded and not window.plays_next()

    # -- settings
    def restore(self, settings):
        self.enabled = saved(settings)
        # A player that crashed (or was killed) while it held HDR on left its marker.
        if SYSTEM is None or not markers():
            return
        for device in restore_stale(SYSTEM):
            self._note(f'turned off on {device}: an earlier session had left it on')
        left = left_on()
        if left:
            self._note(f'markers from an earlier Windows start or sign-in ({", ".join(left)}): nothing switched')
            self.window_shown()

    def window_shown(self):
        """The window shows where the viewer sees its messages (PlayerWindow.can_warn): Windows HDR left on before
        a restart is said there and its markers go, so the other player's window does not say it again."""
        if SYSTEM is None or not self.window.can_warn():
            return
        left = left_on()
        if left:
            self.window.warn(LEFT_ON)
            for path in left.values():
                clear_marker(path)
            self._note(f'markers from an earlier Windows start or sign-in dropped ({", ".join(left)})')

    def set_enabled(self, on):
        self.settings.setValue(SETTING, 'on' if on else 'off')
        self._take(on)

    def _take(self, on):
        """The setting is `on` now: switch for the video, or turn off what the player turned on."""
        self.enabled = bool(on)
        if self.enabled:
            self.evaluate()
        else:
            self.why = ''
            self.restore_hdr(reason='the setting was turned off')
        self._refresh_menu()

    # -- hooks
    def file_loaded(self):
        if self.taken_over != self._opened():
            self.taken_over = None
        self._take(saved(self.settings))      # one choice for both players: the other's change from its next video

    def property(self, name, data):
        if name == 'video-params':
            self.evaluate()
        elif name == 'eof-reached':
            self.evaluate()             # mpv at the end or back from it (DisplayIntegration.at_end, read by ended)

    def up_next_changed(self):
        self.evaluate()

    def file_closed(self):
        self.taken_over = None
        self.restore_hdr(quiet=True, reason='the file was closed')

    def screen_changed(self):
        if not self.window.picture_placed():
            return                  # the page's surface is not placed yet: its first placement says where it is
        if self.switched is not None and self._device() != self.switched.device:
            self.restore_hdr(quiet=True, reason='the window moved to another display')
        self.evaluate()

    def close(self):
        # First: nothing that runs after this may turn HDR on again. The features close before the window
        # sets _closing and while it still reads loaded; a switch's output timer (switching ->
        # target_settled -> display_changed) that ran out after the close would.
        self.closed = True
        self._follow += 1
        self.restore_hdr(quiet=True, follow=False, reason='the player closed')
        self.pending = [switch for switch in self.pending if not undo(switch)]
        if not self.pending:
            _ACTIVE.pop(id(self), None)

    def display_changed(self):
        # The output format (SDR output needs no HDR) or the display's own state changed.
        # A switch is confirmed the first time HDR reads on, here or at the re-probe 2 s after
        # it (a slow TV may need longer); only then does HDR read off mean the user turned it off.
        # Not soon after a refresh-rate change: Windows drops HDR itself for a rate the display cannot
        # run in HDR and turns it back on with the rate restored, so HDR is read again a little later.
        switch = self.switched
        if switch is not None:
            state = _guarded('reading the Windows HDR state', switch.api.state, switch.device)
            if state is not None and state.enabled is True:
                switch.confirmed = True
            elif state is not None and state.enabled is False and switch.confirmed:
                from .local_refresh import HDR_CHECK_MS, mode_changed_recently
                if mode_changed_recently():
                    QTimer.singleShot(HDR_CHECK_MS, self.window, self._read_again)
                else:
                    self._let_go(switch)
        self.evaluate()

    def _read_again(self):
        if self.switched is not None and not self.closing():
            self.display_changed()

    # -- switching
    def _note(self, text):
        log.info('Windows HDR %s', text)
        try:
            self.backend.note(f'Player: Windows HDR {text}')
        except RuntimeError:        # the window is being destroyed
            pass

    def _device(self):
        return _guarded('finding the display', lambda: SYSTEM.device_for_window(int(self.window.winId())),
                        default='') or ''

    def wanted(self):
        """(True / False / None for not known yet, why not)."""
        window = self.window
        if (not self.enabled or window._parked or window.calibrating() or not (window.loaded or window.loading)
                or self.ended):
            return False, ''
        display = window.display
        if display.setup.mode == 'sdr':
            return False, 'output format is SDR'
        if window.loading or display.at_end:
            # A video opens: its own frames decide. At an end with something next nothing changes: a held switch is
            # carried to it, none is made; once let go, the next video's own picture, or a seek back, decides.
            return None, ''
        kind = display.source() or display.predicted()      # this video's, never the one before (kind's last_kind)
        if kind is None or kind == 'hdr' and not window.picture_placed():
            return None, ''         # not known yet: the video's kind, or the display the page's surface shows it on
        return (True, '') if kind == 'hdr' else (False, 'waits for an HDR video')

    def closing(self):
        """The window closes (or closed): HDR may go off, never on."""
        return self.closed or bool(getattr(self.window, '_closing', False))

    def evaluate(self):
        if not self.enabled or self.closing():
            return
        want, why = self.wanted()
        if want is None:
            return
        if not want:
            self._set_why(why)
            reason = why or ('the video ended' if self.ended else 'the file was closed')
            if not self.restore_hdr(reason=reason):
                self._refresh_menu()
            return
        if self.switched is not None:
            self._set_why('')
            return
        if self.taken_over is not None and self.taken_over == self._opened():
            self._set_why(TAKEN_OVER)
            return
        self._set_why(self._switch())
        self._refresh_menu()

    def _set_why(self, why):
        self.why = why
        if why and why != self._said and why != 'waits for an HDR video':
            self._note(f'not turned on: {why}')
        self._said = why

    def _switch(self):
        """Turn Windows HDR on; '' when it did, else why not."""
        if self.closing():
            return 'the player is closing'
        if SYSTEM is None:
            return 'needs Windows'
        device = self._device()
        if not device:
            return 'display not found'
        if device in self.refused:
            return 'Windows refused it on this display'
        state = _guarded('reading the Windows HDR state', SYSTEM.state, device)
        if state is None or state.enabled is None:
            return 'Windows does not report this display'
        if state.enabled:
            return 'Windows HDR is already on'
        if state.supported is False:
            return 'this display has no HDR mode'
        if state.supported is None:
            # Before Windows 11 24H2 Windows does not say whether a display has HDR, and the old
            # switch would turn on automatic colour management on a wide-gamut SDR display.
            return 'Windows does not say whether this display has HDR'
        path = marker_for(device)
        marker = read_marker(path)
        if marker is not None and marker.get('pid') != os.getpid() and owner_running(marker):
            return 'another player window switched it'
        write_marker(path, device, None, extra={'session': display_hdr.logon_session()})   # before the switch
        ok = bool(_guarded('turning Windows HDR on', SYSTEM.set_hdr, device, True, default=False))
        if not ok:
            clear_marker(path)
            self.refused.add(device)
            self._note(f'refused by Windows on {device}')
            self.window.show_text('Windows HDR: Windows refused to turn it on', 3000)
            return 'Windows refused it on this display'
        self.switched = Switch(SYSTEM, path, device)
        _ACTIVE[id(self)] = self
        _hook_exit()
        self._note(f'turned on for an HDR video on {device}')
        self.window.hdr_switched(device, True)      # a refresh rate switched there may be back at the desktop's
        self.window.show_text('Windows HDR on for this video', 3000)
        self._follow_up(True)
        return ''

    def _let_go(self, switch):
        """The user turned HDR off in Windows after the switch: theirs from now on."""
        self.switched = None
        if not self.pending:
            _ACTIVE.pop(id(self), None)
        _drop_marker(switch.marker)
        self.taken_over = self._opened()
        self._note(f'turned off in Windows on {switch.device}: the player lets go for this video')
        self._refresh_menu()

    def _opened(self):
        """The file or stream that plays (the window's ``opened``), None for none."""
        return self.window.opened or None

    def restore_hdr(self, quiet=False, follow=True, reason=''):
        """Windows HDR off again (if the player turned it on). True when it did."""
        switch = self.switched
        if switch is None:
            return False
        self.switched = None
        if not self.pending:
            _ACTIVE.pop(id(self), None)
        ok, sent = _undo(switch)
        if not ok:
            self.pending.append(switch)
            _ACTIVE[id(self)] = self
            self._note(f'could not be turned off on {switch.device}')
            self.window.show_text('Could not turn Windows HDR off · it is tried again when the player closes', 4000)
        else:
            self._note(f'turned off again on {switch.device}' + (f': {reason}' if reason else ''))
            if sent:
                self.window.hdr_switched(switch.device, False)
            if not quiet:
                self.window.show_text('Windows HDR off again', 2000)
        if follow:
            self._follow_up(False)
        self._refresh_menu()
        return True

    def _follow_up(self, hdr):
        """Re-probe at FOLLOW_AT_MS after a switch to `hdr`, until the probe reads it."""
        self._follow += 1
        serial = self._follow
        for at in FOLLOW_AT_MS:
            QTimer.singleShot(at, self.window, lambda: self._follow_display(hdr, serial))

    def _follow_display(self, hdr=None, serial=None):
        """The output follows Windows HDR like a monitor change (DisplayIntegration.reprobe, which
        has mpv make its swapchain again for the new state); a switch HDR now reads on for is
        confirmed (display_changed then watches for the user turning it off). Once the probe
        reads `hdr`, the later re-probes of this switch do nothing."""
        if self.closing() or (serial is not None and serial != self._follow):
            return
        switch = self.switched
        if switch is not None and not switch.confirmed:
            state = _guarded('reading the Windows HDR state', switch.api.state, switch.device)
            switch.confirmed = state is not None and state.enabled is True
        display = self.window.display
        display.reprobe()
        info = display.info
        if hdr is not None and info is not None and info.hdr_enabled is hdr and serial == self._follow:
            self._follow += 1           # settled: the later ones of this switch are not needed

    # -- UI
    def row_value(self):
        if not self.enabled:
            return ''
        if self.switched is not None:
            return 'Turned on for this video'
        return self.why[:1].upper() + self.why[1:]

    def live_value(self):
        return (self.enabled, self.switched is not None, self.why)

    def display_rows(self):
        switch = {'kind': 'toggle', 'title': TITLE, 'value': switch_value(self.enabled, self.row_value()),
                  'checked': self.enabled, 'change': {'hdr_switch': not self.enabled}, 'next': 'display', 'tip': '',
                  'glyph': 'monitor-shimmer', **(OFF_WINDOWS.row() if SYSTEM is None else {})}
        return [{'kind': 'section', 'text': 'Windows HDR'}, switch, {'kind': 'note', 'text': NOTE, 'tone': 'muted'}]

    def _refresh_menu(self):
        menu = getattr(self.window, 'settings_menu', None)
        if menu is not None:
            menu.refresh_status()


FEATURES = (HdrSwitchFeature,)
