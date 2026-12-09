# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""A page's playlist, in both desktop players' windows (design 11.31): the entries mpv expands a web address into,
which it opens itself. mpv's ytdl hook lists the page (one yt-dlp run) and replaces the address by its entries; the
backend follows them (MpvBackend.expanded), and this feature follows mpv's playlist: the Playlist page lists the
entries, Next and Previous and Up next go through them (player_next), an entry that fails says why while the next
one plays, and the end of the last one is the end of the address. The local player's Shuffle and Repeat
(local_queue) order them; the YouTube player's own window plays them in the page's order.

The list lives in mpv's playlist and in this feature while the address is open: nothing of it is kept.
"""
from dataclasses import dataclass
import unicodedata

from .local_features import Feature
from .local_media import stream_name

# The page's own title for its playlist (yt-dlp's playlist_title): mpv's ytdl hook gives it as this tag to each
# entry of a page whose yt-dlp result names one.
PAGE_TITLE = 'metadata/by-key/ytdl_playlist_title'
ISOLATE = '\u2068{}\u2069'      # a title in its own direction: a right-to-left one leaves " · 3 videos" in order
# The marks that set a direction (Unicode's bidirectional controls): one in a title could turn the count around.
DIRECTION_MARKS = frozenset('\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069')


def kept_title(text):
    """A title worth keeping: not empty, not an address (mpv's title before it knows one)."""
    text = str(text or '').strip()
    return '' if not text or '://' in text else text[:120]


def _page_title(text):
    """A page's title for its heading: one line, without control characters or direction marks, else ''.
    Joiners and other format characters stay: Persian, Indic scripts and emoji need them."""
    text = ''.join(c for c in text if c.isspace() or not (unicodedata.category(c) == 'Cc' or c in DIRECTION_MARKS))
    return kept_title(' '.join(text.split()))


@dataclass(frozen=True)
class PageEntry:
    """An entry of a page's playlist as Up next and the buttons name it."""
    index: int
    id: int
    url: str
    title: str = ''

    @property
    def name(self):
        return stream_name(self.url, self.title)


def page_playlist_of(window):
    """The window's PagePlaylistFeature (both players' windows have one), or None (tests may build windows
    without it)."""
    return next((f for f in getattr(window, 'features', ()) if isinstance(f, PagePlaylistFeature)), None)


class PagePlaylistFeature(Feature):
    OBSERVE = ('playlist', PAGE_TITLE)

    def __init__(self, window):
        super().__init__(window)
        self.reset()
        self.failures = {}            # entry id -> why it could not open
        self.page_url = ''            # the page whose playlist mpv expanded

    def reset(self):
        """Another address is asked for (each window's open): nothing of the last one's playlist is shown."""
        self.playlist = []            # mpv's playlist, including entries just inserted by a redirect
        self.asked_index = None       # the entry last asked for (play_entry)
        self.starting = None          # its id until mpv starts it, which then plays (play_entry)
        self.order = None             # with Shuffle: the page's entries in play order (indices), made for
        self._order_for = None        # these entries and this turn of Shuffle (play_order)
        self.reopened = None          # (entry id, the status line) of the entry opened again (play_again)
        self.page_title = ''          # the open page's title for its playlist (PAGE_TITLE), once an entry gives it

    def _address(self):
        """The web address the window has open (its page, while its entries play), else ''."""
        opened = self.window.opened
        return opened if isinstance(opened, str) and opened.startswith(('http://', 'https://')) else ''

    def _changed(self):
        """mpv's playlist or the page's title changed: the window follows (PlayerWindow.page_playlist_changed). An
        entry's start, its load or failure are the window's own events, which it follows itself."""
        self.window.page_playlist_changed()

    def page_entries(self, *, pending=False):
        """The page's playlist. The play order can use inserted ids while the rows wait for their addresses."""
        if not self._address() or len(self.playlist) < 2:
            return []
        expanded = getattr(self.backend, 'expanded', set())
        if not all(entry.get('id') in expanded and (pending or 'filename' in entry) for entry in self.playlist):
            return []
        return [PageEntry(i, entry.get('id'), str(entry.get('filename', '')), str(entry.get('title') or ''))
                for i, entry in enumerate(self.playlist)]

    def entry_address(self, entry):
        """The address of the entry of mpv's playlist with the id ``entry`` ('' when it is not there)."""
        return next((str(item.get('filename') or '') for item in self.playlist
                     if isinstance(item, dict) and item.get('id') == entry), '')

    def playing_address(self):
        """The address of the entry of the page's playlist mpv plays or opens, '' while none does."""
        entry = getattr(self.backend, 'current_entry', None)
        if not self._address() or entry not in getattr(self.backend, 'expanded', set()):
            return ''
        return self.entry_address(entry)

    def current_index(self, entries=None):
        """The entry playing, or the one last asked for until mpv's playlist shows it (a second
        Next before mpv's playlist property changes goes on from there, not from the old one)."""
        entries = self.page_entries() if entries is None else entries
        if not entries:
            return None
        if self.asked_index is not None and self.asked_index < len(entries):
            return self.asked_index
        return next((i for i, entry in enumerate(self.playlist) if entry.get('current')), None)

    def play_order(self, entries, at):
        """The page's entries in the order Next goes through them (indices): the page's own, or with the playlist's
        Shuffle (local_queue) a shuffled order, the entry ``at`` first, made again when the entries change or Shuffle
        is turned on again; the list keeps its order."""
        from .local_queue import queue_of
        queue = queue_of(self.window)
        if queue is None or not queue.shuffle:
            return list(range(len(entries)))
        made_for = (tuple(entry.id for entry in entries), queue.shuffle_turns)
        if self._order_for != made_for:
            rest = [entry.index for entry in entries if entry.index != at]
            queue.shuffler.shuffle(rest)
            self.order, self._order_for = [at, *rest], made_for
        return self.order

    def neighbor(self, step):
        """The entry Next (step > 0) or Previous goes to, in play order; past either end only with Repeat ▸ The whole
        playlist (a page that has played through stops); None when there is none."""
        from .local_queue import queue_of
        entries = self.page_entries()
        at = self.current_index(entries)
        if at is None:
            return None
        order = self.play_order(entries, at)
        place = order.index(at) + (1 if step > 0 else -1)
        queue = queue_of(self.window)
        if queue is not None and queue.repeat == 'all':
            place %= len(order)
        return entries[order[place]] if 0 <= place < len(order) and order[place] != at else None

    def play_entry(self, entry):
        """mpv plays ``entry`` of the page's playlist, from its start and playing, as a file opened does: the
        command's request id (None: mpv is away)."""
        self.failures.pop(entry.id, None)
        self.asked_index = entry.index
        self.starting = entry.id
        return self.backend.command('playlist-play-index', entry.index)

    def play_again(self, entry, status):
        """mpv opens the entry ``entry`` it plays again (another Quality, a sign-in); its start says ``status``."""
        self.reopened = (entry, status)
        return self.backend.command('playlist-play-index', 'current')

    def after_failure(self, message):
        """Whether playback continues and the entry the window must ask mpv to open, if any."""
        entries = self.page_entries(pending=True)
        failed = message.get('playlist_entry_id')
        at = next((entry.index for entry in entries if entry.id == failed), None)
        if at is None:
            return False, None
        if self.asked_index is not None and self.asked_index != at:
            return True, None                       # another entry was already asked for
        order = self.play_order(entries, at)
        place = order.index(at) + 1
        if place == len(order):
            return False, None                      # a failure never wraps
        following = entries[order[place]]
        return True, None if following.index == at + 1 else following

    def entry_goes_on(self, message):
        """The window stays on the video when another entry follows the failure."""
        return self.after_failure(message)[0]

    def open_after_failure(self, message):
        """mpv opens the next index itself. Ask for a shuffled successor when needed."""
        _, entry = self.after_failure(message)
        if entry is not None:
            self.play_entry(entry)

    def end_after_failure(self, message):
        """A failed entry ends the address (the last in play order): mpv, which opens the page's next entry
        itself, is stopped when the page has one (with Shuffle, an entry the order has played)."""
        entries = self.page_entries(pending=True)
        failed = message.get('playlist_entry_id')
        at = next((entry.index for entry in entries if entry.id == failed), None)
        if at is not None and at + 1 < len(entries):
            self.backend.command('stop')

    def opens_anew(self, message):
        """``message`` (a start-file) starts an entry of the page's playlist as another video: any but the entry
        opened again (play_again)."""
        entry = message.get('playlist_entry_id')
        return (entry is not None and entry in getattr(self.backend, 'expanded', set()) and bool(self._address())
                and (self.reopened is None or self.reopened[0] != entry))

    def entry_not_opened(self, entry, found):
        """The entry ``entry`` could not open and the next one opens (entry_goes_on): its row, the picture and the
        Playback log say why, in yt-dlp's words as the player reads them (ytdlp.failure's (kind, text), None when
        it said nothing the player knows)."""
        reason = found[1] if found is not None else 'it could not be loaded'
        self.failures[entry] = reason
        self.window.show_text(f'Could not open this entry: {reason} · the next one opens', 6000)
        self.backend.note(f'Player: playlist entry not opened: {reason}')

    def playlist_label(self):
        entries = self.page_entries()
        at = self.current_index(entries)
        return f'{at + 1}/{len(entries)}' if at is not None else None

    def fill_playlist(self, menu):
        """The page's playlist at the top of the Playlist page: its entries, the one playing, the
        one opening, the ones that failed and why. The row of the one playing, None for none."""
        entries = self.page_entries()
        if not entries:
            return None
        at = self.current_index(entries)
        heading = ISOLATE.format(self.page_title) if self.page_title else "This page's playlist"
        menu.section(f'{heading} · {len(entries)} videos')
        reveal = None
        for entry in entries:
            playing = entry.index == at
            why = self.failures.get(entry.id)
            value = (f'Failed · {why}' if why else 'Opening…' if playing and self.window.loading else '')
            row = menu.row(entry.name, value, 'play' if playing else 'web', checked=playing,
                           callback=lambda _=False, e=entry: (menu.hide(), self.window.open_page_entry(e)),
                           opens='address')
            row.setToolTip(stream_name(entry.url) if not entry.title else entry.title)
            if playing:
                reveal = row
        return reveal

    def view(self):
        """What the Playlist page shows of the page's playlist: re-rendered when it changes."""
        return (tuple(self.page_entries()), self.current_index(), tuple(self.failures.items()),
                bool(self.window.loading), self.page_title)

    # -- events
    def _set_playlist(self, rows):
        self.playlist = rows
        self._changed()

    def property(self, name, data):
        if name == 'playlist':
            # mpv's playlist says where it is: the entry asked for, another (it went elsewhere), or
            # still the old one (playlist-play-index failed); its own current counts from now on.
            self.asked_index = None
            self._set_playlist(data if isinstance(data, list) else [])
        elif name == PAGE_TITLE:
            # Kept while the next entry opens (the tag is gone until its hook sets it again). Only an entry of the
            # open page's playlist gives it, with no other open on its way: not a tag of the last page's entry that
            # arrives after another address was asked for (its loadfile forgets the entries; the local player may
            # still read its manifest).
            title = _page_title(data) if isinstance(data, str) else ''
            backend = self.backend
            if (title and not self.window.open_on_its_way()
                    and backend.current_entry in getattr(backend, 'expanded', set())):
                self.page_title = title
                self._changed()

    def event(self, message):
        event = message.get('event')
        backend = self.backend
        if event == 'start-file':
            entry = message.get('playlist_entry_id')
            if entry is not None and entry in getattr(backend, 'expanded', set()) and self._address():
                # mpv opens an entry of the page's playlist itself: the window shows it opening, and
                # keeps it at its end (keep-open=always), so Up next counts down to the next one.
                window = self.window
                window.loading, window.loaded = True, False
                from .local_queue import queue_of
                queue = queue_of(window)
                if queue is not None and queue.shuffle:
                    entries = self.page_entries(pending=True)
                    at = next((item.index for item in entries if item.id == entry), None)
                    if at is not None:
                        self.play_order(entries, at)
                again = self.reopened is not None and self.reopened[0] == entry
                window.status.setText(self.reopened[1] if again else 'Opening video…')
                self.reopened = None
                if entry == self.starting:
                    # the entry asked for plays (mpv paused the one before at its end: keep-open), from its start
                    # as mpv opens it; it is told now, while mpv opens it, not before (the one playing would go on)
                    self.starting = None
                    window.set_load_pause(False)
                    backend.set('pause', False)
                backend.set('file-local-options/keep-open', 'always')
                self.page_url = self.page_url or self._address()
        elif event == 'end-file' and message.get('reason') == 'redirect':
            self._expanded(message)

    def _expanded(self, message):
        """Replace the redirected row in place until mpv gives the playlist with its names and addresses."""
        inserted = [{'id': entry} for entry in message.get('inserted_ids', ())]
        if inserted:
            parent = message.get('playlist_entry_id')
            ids = [row.get('id') for row in self.playlist]
            if parent in ids:
                at = ids.index(parent)
                inserted = self.playlist[:at] + inserted + self.playlist[at + 1:]
            self._set_playlist(inserted)

    def file_closed(self):
        self.reset()
        self.failures, self.page_url = {}, ''


FEATURES = (PagePlaylistFeature,)
