# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""What plays next, a part of both players' windows (PlayerWindow, app.py): the viewer's choices of it (Shuffle,
Repeat, Play the next file automatically), Up next, the countdown at a video's end to the next one with its card on
the picture (Play now: N, Cancel: Esc), and Next and Previous (Shift+N, Shift+P, the bar's buttons, the media keys)
through a page's playlist (page_playlist, design 11.31). The local player adds its files (local_app: the playlist,
the folder, the next season); the YouTube player's window, a page's Next and Previous while the page owns the video
(browser_bridge)."""
import random

from PySide6.QtCore import QTimer

from .local_media import media_name
from .page_playlist import PageEntry, page_playlist_of
from .player_ui import UpNextCard, icon_button

REPEATS = {'off': 'Off', 'one': 'This video', 'all': 'The whole playlist'}
REPEAT_SHORT = {'off': 'Off', 'one': 'This video', 'all': 'Playlist'}
REPEAT_NOTE = ('What plays at the end of a video: Off plays the next video in the playlist, This video plays it '
               'again, The whole playlist starts the playlist again after the last video.')
SHUFFLE_TIP = ("Next and Previous follow a shuffled order of the playlist, or of a page's playlist while one plays; "
               'the list keeps its own.')
AUTOPLAY_TITLE = 'Play the next file automatically'
AUTOPLAY_TIP = 'At the end of a video, count down and open the next one (Esc cancels).'


class NextMixin:
    """What plays next. A part of PlayerWindow (app.py)."""
    UP_NEXT_SECONDS = 5
    UP_NEXT_TICK_MS = 1000
    # Previous and Next on the bar: shown while a page's playlist plays (the YouTube player's window: one video
    # otherwise), or always (the local player's: its files too).
    BAR_NEIGHBORS_ALWAYS = False

    def _init_next(self):
        """What plays next on a new window (PlayerWindow.__init__): no countdown; the choices' defaults, which the
        window's settings give again (_restore_next)."""
        self.up_next_target = None
        self.up_next_left = 0
        self.up_next_timer = QTimer(self)
        self.up_next_timer.timeout.connect(self._up_next_tick)
        self.up_next_card = UpNextCard(self, self.play_up_next, self._cancel_up_next)
        self.shuffle = False        # queue/shuffle: Next follows a shuffled order
        self.repeat = 'off'         # REPEATS (queue/repeat)
        self.autoplay_next = True   # library/autoplay: Up next at a video's end
        self.shuffler = random.Random()     # tests seed it
        self.shuffle_turns = 0      # set_shuffle calls: a shuffled order is made again (the files', a page's)

    # -- the viewer's choices, one state each, kept in the window's settings
    def _restore_next(self, settings):
        repeat = settings.value('queue/repeat', 'off')
        self.repeat = repeat if repeat in REPEATS else 'off'
        self.shuffle = settings.value('queue/shuffle', False, bool)
        self.autoplay_next = settings.value('library/autoplay', True, bool)

    def set_shuffle(self, enabled):
        self.shuffle = bool(enabled)
        self.settings.setValue('queue/shuffle', self.shuffle)
        self.shuffle_turns += 1     # a new order, from what plays
        self._choices_changed()

    def set_repeat(self, mode):
        if mode not in REPEATS:
            return
        self.repeat = mode
        self.settings.setValue('queue/repeat', mode)
        if self.loaded:
            self.backend.set('loop-file', 'inf' if mode == 'one' else 'no')    # this file; the next as it opens
        self._choices_changed()

    def _choices_changed(self):
        """Shuffle or Repeat changed: Previous and Next follow, and so does a countdown running, to what is next now,
        ending when nothing is."""
        self._update_neighbor_buttons()
        if self.up_next_target is not None:
            self._find_next(self._retarget_up_next)

    def set_autoplay(self, enabled):
        self.autoplay_next = bool(enabled)
        self.settings.setValue('library/autoplay', self.autoplay_next)
        if not enabled:
            self._cancel_up_next(quiet=True)

    def fill_next_choices(self, menu, stay):
        """The Playlist page's choices of what plays next, one definition for both players: Shuffle, Repeat, Play
        the next file automatically. ``stay(title)``: the page drawn again on that row."""
        menu.toggle_row('Shuffle', '', self.shuffle, lambda _=False: (self.set_shuffle(not self.shuffle), stay('Shuffle')),
                        glyph='shuffle-variant').setToolTip(SHUFFLE_TIP)
        menu.row('Repeat', REPEAT_SHORT[self.repeat], 'repeat', lambda: menu.options('repeat'), arrow=True)
        autoplay = self.autoplay_next
        menu.toggle_row(AUTOPLAY_TITLE, '', autoplay,
                        lambda _=False: (self.set_autoplay(not autoplay), stay(AUTOPLAY_TITLE)),
                        glyph='skip-next').setToolTip(AUTOPLAY_TIP)

    def fill_repeat(self, menu):
        """The Repeat page (both players)."""
        menu.note(REPEAT_NOTE)
        for mode, label in REPEATS.items():
            menu.row(label, checked=self.repeat == mode, callback=menu._stay('repeat', lambda m=mode: self.set_repeat(m),
                                                                             label))

    # -- Next and Previous
    def leading_controls(self):
        """Console widgets placed around play/pause, the first half before it: Previous and Next."""
        self.previous_button = icon_button('skip-previous', self.key_tip('Previous file', 'previous_file',
                                                                          self.key_text('previous_file')),
                                           lambda: self.play_neighbor(-1))
        self.next_button = icon_button('skip-next', self.key_tip('Next file', 'next_file', self.key_text('next_file')),
                                       lambda: self.play_neighbor(1))
        if not self.BAR_NEIGHBORS_ALWAYS:
            for button in (self.previous_button, self.next_button):
                button.hide()       # until a page's playlist plays (_update_neighbor_buttons)
        return [self.previous_button, self.next_button]

    def _update_neighbor_buttons(self):
        """Previous and Next follow what plays: shown while a page's playlist plays, naming its entries."""
        page = page_playlist_of(self)
        shown = page is not None and bool(page.page_entries())
        if self.previous_button.isVisibleTo(self.controls) != shown:
            for button in (self.previous_button, self.next_button):
                button.setVisible(shown)
            self.controls.fit_width()   # play/pause on the centre line again
        self._show_neighbors({step: self._neighbor(step) for step in (-1, 1)})

    def _show_neighbors(self, found, noun='video'):
        """Previous and Next name where they go; greyed, they say there is none (play_neighbor's words: a page's
        video, the local player's files)."""
        for button, step, text in ((self.previous_button, -1, "Previous"), (self.next_button, 1, "Next")):
            target = found.get(step)
            button.setEnabled(target is not None)
            action = "next_file" if step > 0 else "previous_file"
            name = target.name if isinstance(target, PageEntry) else media_name(target) if target is not None else ''
            label = (self.key_tip(f"{text}: {name}", action, self.key_text(action)) if target is not None
                     else f"No {text.lower()} {noun}")
            button.setToolTip(label)
            button.setAccessibleName(label)
        bridge = getattr(self, 'browser_bridge', None)
        if bridge is not None:
            bridge.neighbors_changed()      # the media flyout's ⏮ ⏭

    def _find_next(self, then):
        """then(where Next goes now): an entry of a page's playlist, or None (the local player finds its files off the
        GUI thread)."""
        then(self._neighbor(1))

    def _neighbor(self, step):
        """Where Next (step > 0) or Previous goes: the neighbouring entry of a page's playlist, or None."""
        page = page_playlist_of(self)
        return page.neighbor(step) if page is not None else None

    def _open_target(self, target):
        self.open_page_entry(target)

    def open_page_entry(self, entry):
        """An entry of the playing page's playlist the viewer asks for (Next, Previous, a row of its list) or Up next
        opens: mpv plays it (the entry before plays until then), with the yt-dlp options of its start
        (page_playlist.PagePlaylistFeature, entry_options)."""
        self._withdraw_up_next()
        page_playlist_of(self).play_entry(entry)

    def play_neighbor(self, step):
        """Next (step > 0) or Previous (Shift+N, Shift+P, the bar's buttons, the media keys): the neighbouring entry of
        the window's page playlist; while YouTube's page owns the video, its own Next or Previous (it plays what
        comes next there: BrowserBridge.page_track)."""
        if not self.opened:
            return
        target = self._neighbor(step)
        if target is not None:
            self._open_target(target)       # (the open takes Up next's place: open_page_entry)
            return
        bridge = getattr(self, 'browser_bridge', None)
        if bridge is not None and bridge.page_track('next' if step > 0 else 'previous'):
            return
        self.show_text("No next video" if step > 0 else "No previous video")

    # -- Up next
    def _start_up_next(self):
        """The video reached its end: Up next counts down to the next entry of a page's playlist, if there is one,
        Play the next file automatically is on and no other open is on its way (the local player's adds its
        files)."""
        target = self._neighbor(1) if self.autoplay_next else None
        if target is not None and not self.open_on_its_way():
            self._count_up_next(target)

    def _retarget_up_next(self, target):
        """A countdown running counts down to ``target`` from here, or ends when it is None."""
        if self.up_next_target is None or target == self.up_next_target:
            return      # ended meanwhile, or the same
        if target is None:
            self._cancel_up_next(quiet=True)
        else:
            self._count_up_next(target)

    def _count_up_next(self, target):
        self.up_next_target = target
        self.up_next_left = self.UP_NEXT_SECONDS
        self.up_next_card.show_for(target.name, self.up_next_left, self.key_text("up_next_now"),
                                   self.key_text("escape"))
        self.up_next_timer.start(self.UP_NEXT_TICK_MS)
        self._up_next_tick()

    def _up_next_tick(self):
        target = self.up_next_target
        if target is None:
            self.up_next_timer.stop()
            return
        if self.up_next_left <= 0:
            self.up_next_timer.stop()
            self.up_next_target = None
            self.up_next_card.withdraw()
            self._open_target(target)
            return
        self.up_next_card.count(self.up_next_left)     # the card on the picture: Play now, Cancel
        self.up_next_left -= 1

    def up_next_active(self):
        return self.up_next_target is not None

    def play_up_next(self):
        """Play Up next now (N, the card's Play now)."""
        if self.up_next_target is not None:
            self.up_next_left = 0
            self._up_next_tick()

    def _withdraw_up_next(self):
        """Up next's countdown and its card go, if it runs (True then), for what takes its place and says what plays
        next: an open asked or found, a Next being found, the close."""
        if self.up_next_target is None:
            return False
        self.up_next_target = None
        self.up_next_timer.stop()
        self.up_next_card.withdraw()
        # A check of the output left due at the end (a seek back cancels Up next after end_reached ran)
        # runs once nothing waits there any more.
        self.display.resume_check()
        return True

    def _cancel_up_next(self, quiet=False):
        """Up next ends with nothing in its place (Cancel, Escape, Up next turned off, a seek back): the features
        read what plays next again (up_next_changed)."""
        if not self._withdraw_up_next():
            return False
        self.up_next_changed()
        if not quiet:
            self.show_text("Autoplay cancelled")
        return True
