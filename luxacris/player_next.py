# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""What plays next, a part of both players' windows (PlayerWindow, app.py): Up next, the countdown at a video's
end to the next one with its card on the picture (Play now: N, Cancel: Esc), and Next and Previous (Shift+N,
Shift+P) through a page's playlist (page_playlist, design 11.31). The local player adds its files (local_app:
the playlist, the folder, the next season) and Play the next file automatically."""
from PySide6.QtCore import QTimer

from .page_playlist import page_playlist_of
from .player_ui import UpNextCard


class NextMixin:
    """Up next, Next and Previous. A part of PlayerWindow (app.py)."""
    UP_NEXT_SECONDS = 5
    UP_NEXT_TICK_MS = 1000

    def _init_next(self):
        """Up next's state on a new window (PlayerWindow.__init__): no countdown."""
        self.up_next_target = None
        self.up_next_left = 0
        self.up_next_timer = QTimer(self)
        self.up_next_timer.timeout.connect(self._up_next_tick)
        self.up_next_card = UpNextCard(self, self.play_up_next, self._cancel_up_next)

    # -- Next and Previous
    def _neighbor(self, step):
        """Where Next (step > 0) or Previous goes: the neighbouring entry of a page's playlist, or None."""
        page = page_playlist_of(self)
        return page.neighbor(step) if page is not None else None

    def _open_target(self, target):
        self.open_page_entry(target)

    def open_page_entry(self, entry):
        """An entry of the playing page's playlist the viewer asks for (Next, Previous, a row of its list) or Up next
        opens: mpv plays it (the entry before plays until then), with the yt-dlp options of now (player_source)."""
        self._withdraw_up_next()
        self._ytdl_ready()
        page_playlist_of(self).play_entry(entry)

    def play_neighbor(self, step):
        """Next (step > 0) or Previous (Shift+N, Shift+P): the neighbouring entry of a page's playlist."""
        if not self.opened:
            return
        target = self._neighbor(step)
        if target is None:
            self.show_text("No next video" if step > 0 else "No previous video")
            return
        self._open_target(target)       # (the open takes Up next's place: open_page_entry)

    # -- Up next
    def _start_up_next(self):
        """The video reached its end: Up next counts down to the next entry of a page's playlist, if there is one
        and no other is on its way (the local player's adds its files and Play the next file automatically)."""
        target = self._neighbor(1)
        if target is not None and not self.open_on_its_way():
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
        """Up next's countdown goes, if it runs (True then), for what takes its place and says what plays next: an
        open asked or found, a Next being found, the close."""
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
