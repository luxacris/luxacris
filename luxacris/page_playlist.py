# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""A page's playlist, in both desktop players' windows (design 11.31): the entries mpv expands a web address into,
which it opens itself. mpv's ytdl hook lists the page (one yt-dlp run) and replaces the address by its entries; the
backend names them, and this feature follows that expansion and mpv's playlist: the Playlist page lists the
entries, Next and Previous and Up next go through them (player_next), in the order the window's Shuffle and Repeat
give; an entry that fails says why in the window's words while the next one plays, and the end of the last one is
the end of the address. Both windows' rules for an entry (asked for, starting, failing) are this feature's; each
window gives its words and what it forgets at a new video (PlayerWindow.entry_failure_words, entry_opens).

Each entry gets its yt-dlp options as it starts, whichever player: mpv_scripts/ytdlp_addresses.lua holds its load and
asks, this feature answers with the options its window decides then (PlayerWindow.entry_options: its sign-in by the
choice of then, within the load the entry belongs to) and keeps what it runs with once mpv took them
(entry_applied).

The list lives in mpv's playlist and in this feature while the address is open: nothing of it is kept.
"""
from dataclasses import dataclass
import json
import unicodedata

from .field_check import Video, unchecked_address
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


def address_video(address):
    """A web address's Video (field_check.Video) from the address alone: a YouTube video by its id, another address as
    it is, and why Auto crop cannot look at it (a stream: not a file on this PC)."""
    from .browser_protocol import youtube_id
    try:
        key = youtube_id(address, direct=True)
    except ValueError:
        key = address
    return Video(key, unchecked_address(address))


def page_playlist_of(window):
    """The window's PagePlaylistFeature (both players' windows have one), or None (tests may build windows
    without it)."""
    return next((f for f in getattr(window, 'features', ()) if isinstance(f, PagePlaylistFeature)), None)


@dataclass
class Asked:
    """An entry of the page's playlist the window asked mpv for (play_entry), until mpv starts it, ends it or refuses
    it: ``request``, mpv's request id; ``record``, the window's own of the open (the local
    player's, local_open.Open); ``listed``: mpv's playlist changed since, and says where mpv is from then on (the
    entry asked, another, or still the one before when the command failed)."""
    entry: PageEntry
    request: object
    record: object = None
    listed: bool = False


class PagePlaylistFeature(Feature):
    OBSERVE = ('playlist', PAGE_TITLE)

    def __init__(self, window):
        super().__init__(window)
        self._clear()

    def reset(self):
        """The page's playlist ends (another open, a close, its last entry failing, a new mpv): nothing of it is shown
        or kept (the window follows: its rows, Previous and Next)."""
        shown = bool(self.playlist or self.page_title)
        self._clear()
        if shown:
            self._changed()

    def _clear(self):
        self.ids = set()              # the entries of the address's expansion (_expanded): the page's, until it ends
        self.playlist = []            # mpv's playlist, including entries just inserted by a redirect
        self.asked = None             # Asked: the entry asked for, until mpv starts, ends or refuses it
        self.order = None             # with Shuffle: the page's entries in play order (indices), made for
        self._order_for = None        # these entries and this turn of Shuffle (play_order)
        self.reopened = None          # (entry id, the status line) of the entry opened again (play_again)
        self.page_title = ''          # the open page's title for its playlist (PAGE_TITLE), once an entry gives it
        self.failures = {}            # entry id -> why it could not open
        self.unnamed = {}             # entry id -> its Video, started before mpv gave its address (playing_video)
        self.answered = None          # (request, entry id, address, record) of the last answer, until mpv took it

    def _address(self):
        """The web address the window has open (its page, while its entries play), else ''."""
        opened = self.window.opened
        return opened if isinstance(opened, str) and opened.startswith(('http://', 'https://')) else ''

    def _changed(self):
        """What the page's playlist shows changed (mpv's playlist, the page's title, the entry asked, opening,
        loaded or failed): the window follows (PlayerWindow.page_playlist_changed: its open Playlist page, Previous
        and Next)."""
        self.window.page_playlist_changed()

    def _entry(self, entry):
        """Whether ``entry`` (an id of mpv's playlist) is an entry of the open page's playlist."""
        return entry is not None and entry in self.ids and bool(self._address())

    def page_entries(self, *, pending=False):
        """The page's playlist. The play order can use inserted ids while the rows wait for their addresses."""
        if not self._address() or len(self.playlist) < 2:
            return []
        if not all(entry.get('id') in self.ids and (pending or 'filename' in entry) for entry in self.playlist):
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
        return self.entry_address(entry) if self._entry(entry) else ''

    def playing_video(self):
        """The video of the entry of the page's playlist mpv plays or opens (field_check.Video), None while none does:
        its address's. One started before mpv gives its address (the first of a page's playlist) is the video the
        window's address names (mpv starts the playlist at it), else one of its own, the same as it opens again (by
        its id), which its address names once mpv gives it (_name_unnamed): the view's session goes on with it."""
        entry = getattr(self.backend, 'current_entry', None)
        if not self._entry(entry):
            return None
        address = self.entry_address(entry)
        if address:
            return address_video(address)
        opened = self.window.opened_video
        if opened is not None and opened.key != self._address():
            return opened
        return self.unnamed.setdefault(entry, Video(('entry', entry), unchecked_address(self._address())))

    def _name_unnamed(self):
        """mpv gave the addresses of entries started before: each one's Video is its video's from now on."""
        for entry, video in list(self.unnamed.items()):
            address = self.entry_address(entry)
            if address:
                video.key = address_video(address).key
                del self.unnamed[entry]

    def current_index(self, entries=None):
        """The entry playing (or opening: mpv started it), or the one asked for until mpv's playlist shows where mpv
        is (a second Next before then goes on from it, not from the one still playing)."""
        entries = self.page_entries() if entries is None else entries
        if not entries:
            return None
        asked = self.asked
        if asked is not None and not asked.listed and asked.entry.index < len(entries):
            return asked.entry.index
        started = getattr(self.backend, 'current_entry', None)
        return next((entry.index for entry in entries if entry.id == started),
                    next((i for i, entry in enumerate(self.playlist) if entry.get('current')), None))

    def play_order(self, entries, at):
        """The page's entries in the order Next goes through them (indices): the page's own, or with Shuffle (the
        window's, player_next) a shuffled order, the entry ``at`` first, made again when the entries change or
        Shuffle is turned on again; the list keeps its order."""
        window = self.window
        if not window.shuffle:
            return list(range(len(entries)))
        made_for = (tuple(entry.id for entry in entries), window.shuffle_turns)
        if self._order_for != made_for:
            rest = [entry.index for entry in entries if entry.index != at]
            window.shuffler.shuffle(rest)
            self.order, self._order_for = [at, *rest], made_for
        return self.order

    def neighbor(self, step):
        """The entry Next (step > 0) or Previous goes to, in play order; past either end only with Repeat ▸ The whole
        playlist (a page that has played through stops); None when there is none."""
        entries = self.page_entries()
        at = self.current_index(entries)
        if at is None:
            return None
        order = self.play_order(entries, at)
        place = order.index(at) + (1 if step > 0 else -1)
        if self.window.repeat == 'all':
            place %= len(order)
        return entries[order[place]] if 0 <= place < len(order) and order[place] != at else None

    def play_entry(self, entry, record=None):
        """mpv plays ``entry`` of the page's playlist, playing as a file opened does (its start: event); ``record``
        the window's own of the open. The command's request id (None: mpv is away, and nothing is asked)."""
        self.failures.pop(entry.id, None)
        request = self.backend.command('playlist-play-index', entry.index)
        self.asked = Asked(entry, request, record) if request is not None else None
        self._changed()
        return request

    def cancel_asked(self):
        """An open asked since takes the window: the entry asked is no longer on its way."""
        if self.asked is not None:
            self.asked = None
            self._changed()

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
        if self.asked is not None and self.asked.entry.index != at:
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

    def entry_failure(self, message):
        """An entry's failure (an end-file with an error) while another follows in play order (never round, so a page
        whose entries all fail ends): the window stays on the video, the entry's row, the picture and the Playback
        log say why in the window's words (PlayerWindow.entry_failure_words), and mpv opens the next entry (the window
        asks for a shuffled one). True for such a failure; any other is the window's own (it ends the address: mpv,
        which would open the page's next entry itself, is stopped)."""
        if message.get('event') != 'end-file' or message.get('reason') != 'error':
            return False
        goes_on, following = self.after_failure(message)
        if not goes_on:
            self._end_after_failure(message)
            return False
        reason = self.window.entry_failure_words(message)
        self.failures[message.get('playlist_entry_id')] = reason
        self._changed()
        self.window.show_text(f'Could not open this entry: {reason} · the next one opens', 6000)
        self.backend.note('Player: playlist entry not opened: {}', reason)
        if following is not None:
            self.play_entry(following)
        return True

    def _end_after_failure(self, message):
        """A failed entry ends the address (the last in play order): mpv, which opens the page's next entry
        itself, is stopped when the page has one (with Shuffle, an entry the order has played)."""
        entries = self.page_entries(pending=True)
        failed = message.get('playlist_entry_id')
        at = next((entry.index for entry in entries if entry.id == failed), None)
        if at is not None and at + 1 < len(entries):
            self.backend.command('stop')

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
        self._name_unnamed()
        self._changed()

    def property(self, name, data):
        if name == 'playlist':
            if self.asked is not None:
                self.asked.listed = True
            self._set_playlist(data if isinstance(data, list) else [])
        elif name == PAGE_TITLE:
            # Kept while the next entry opens (the tag is gone until its hook sets it again). Only an entry of the
            # open page's playlist gives it, with no other open on its way: not a tag of the last page's entry that
            # arrives after another address was asked for (its loadfile forgets the entries; the local player may
            # still read its manifest).
            title = _page_title(data) if isinstance(data, str) else ''
            if title and not self.window.open_on_its_way() and self._entry(self.backend.current_entry):
                self.page_title = title
                self._changed()

    def event(self, message):
        event = message.get('event')
        asked = self.asked
        if asked is not None:
            if message.get('request_id') == asked.request and message.get('error', 'success') != 'success':
                self.asked = None
                self.window.entry_refused(asked.record)     # mpv refused it (the window said why: command_error)
            elif message.get('playlist_entry_id') == asked.entry.id and event in ('start-file', 'end-file'):
                self.asked = None
        if event == 'start-file':
            entry = message.get('playlist_entry_id')
            if self._entry(entry):
                self._entry_starts(entry, asked is not None and asked.entry.id == entry)
        elif event == 'end-file' and message.get('reason') == 'redirect':
            self._expanded(message)
        elif event == 'client-message':
            args = message.get('args') or []
            if args[:1] == ['luxacris-entry'] and len(args) == 4:
                self._answer(*args[1:])
            elif args[:1] == ['luxacris-entry-applied'] and len(args) == 2:
                self._applied(args[1])

    def _answer(self, request, entry, address):
        """mpv starts ``address``, an entry of a page's playlist (mpv's ``entry``), and waits for its options (the
        script's question ``request``). An entry of the load in force (the backend's expansion of the last address
        mpv was told to load: each loadfile starts another) gets what its window decides for it now (entry_options);
        one whose load another has replaced gets an empty answer, which releases it. Written at once
        (MpvBackend.command_now): mpv waits for it."""
        answer, self.answered = '', None
        if entry.lstrip('-').isdigit() and int(entry) in self.backend.expanded:
            given, record = self.window.entry_options(address)
            answer, self.answered = json.dumps(given), (request, int(entry), address, record)
        self.backend.command_now('script-message', 'luxacris-entry-options', request, answer)

    def _applied(self, request):
        """mpv took the answer to ``request``: what the entry runs with is its window's record (entry_applied), while
        its load is still the one in force."""
        if self.answered is not None and self.answered[0] == request and self.answered[1] in self.backend.expanded:
            _, _, address, record = self.answered
            self.answered = None
            self.window.entry_applied(address, record)

    def _entry_starts(self, entry, was_asked):
        """mpv opens an entry of the page's playlist itself: the window shows it opening (mpv keeps it at its end,
        mpv_scripts/ytdlp_addresses.lua, so Up next counts down to the next one); one asked for plays as a file
        opened does (mpv paused the one before at its end, keep-open: told now, as mpv opens it, not before, or the
        one still playing would go on); any but the one opened again is another video (PlayerWindow.entry_opens)."""
        window = self.window
        window.loading, window.loaded = True, False
        if window.shuffle:
            entries = self.page_entries(pending=True)
            at = next((item.index for item in entries if item.id == entry), None)
            if at is not None:
                self.play_order(entries, at)
        again = self.reopened is not None and self.reopened[0] == entry
        window.status.setText(self.reopened[1] if again else 'Opening video…')
        self.reopened = None
        if was_asked:
            window.set_load_pause(False)
            self.backend.set('pause', False)
        if not again:
            window.entry_opens()
        self._changed()

    def file_loaded(self):
        if self.ids:
            self._changed()     # an entry loaded: no longer opening

    def _expanded(self, message):
        """mpv replaced the address, or an entry of its, by a playlist (the backend names the entries it inserted):
        the address's own starts the page's playlist anew; an entry's adds its entries in its place. The rows wait
        in place until mpv gives the playlist with their names and addresses."""
        inserted = list(message.get('inserted_ids', ()))
        if not inserted:
            return
        parent = message.get('playlist_entry_id')
        if parent not in self.ids:
            rows = self.playlist
            self._clear()               # a new page's playlist: nothing of another's
            self.playlist = rows
        self.ids |= set(inserted)
        rows = [{'id': entry} for entry in inserted]
        ids = [row.get('id') for row in self.playlist]
        if parent in ids:
            at = ids.index(parent)
            rows = self.playlist[:at] + rows + self.playlist[at + 1:]
        self._set_playlist(rows)

    def file_closed(self):
        self.reset()


FEATURES = (PagePlaylistFeature,)
