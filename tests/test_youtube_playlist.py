# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""A page's playlist in the YouTube player's own window (luxacris.page_playlist, player_next): a playlist address
opened there plays its entries in order with a row each on the Playlist page, as the local player does, with its
words, keys, choices of what plays next and Up next; each entry is a video of its own for the window, and gets the
window's yt-dlp options. mpv and its ytdl hook are stand-ins here (mpv's messages, read by the backend as from its
pipe); test_youtube_playlist_mpv runs them for real."""
import io
import json
import os

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from luxacris import backend as backend_module, page_playlist
from luxacris.local_keys import parse
from luxacris.player_next import AUTOPLAY_TITLE, NextMixin
from isolation import require_isolated

PAGE = 'https://www.youtube.com/playlist?list=PLpage'
IDS = ('entryOne001', 'entryTwo002', 'entryThre03')
TITLES = ('Night walk', 'Harbour', 'Bridge')        # not in the alphabet's order: the rows keep the page's
ENTRIES = [{'filename': f'https://www.youtube.com/watch?v={video}', 'id': 3 + n, 'title': TITLES[n],
            'playlist-path': PAGE} for n, video in enumerate(IDS)]
CHOICES = ['Shuffle', 'Repeat', AUTOPLAY_TITLE]     # the local player's, below the entries
# yt-dlp's words as mpv's ytdl hook says them (its error lines)
PRIVATE = "ERROR: [youtube] entryOne001: Private video. Sign in if you've been granted access to this video"
REMOVED = "ERROR: [youtube] entryTwo002: Video unavailable. This video has been removed by the uploader"
BOT = ("ERROR: [youtube] entryOne001: Sign in to confirm you're not a bot. Use --cookies-from-browser or --cookies "
       "for the authentication.")
AGE = "ERROR: [youtube] entryOne001: Sign in to confirm your age. This video may be inappropriate for some users."
UPCOMING = "ERROR: [youtube] entryOne001: Premieres in 2 hours"


@pytest.fixture
def window(tmp_path, monkeypatch):
    """The YouTube window on a stand-in mpv: its commands (``calls``, a property set as ('set', name, value)) and
    what it shows on the picture (``shown``)."""
    require_isolated('test_youtube_playlist.window')
    QApplication.instance() or QApplication([])
    from luxacris import display_probe
    from luxacris.app import PlayerWindow
    from luxacris.backend import MpvBackend
    monkeypatch.setattr(MpvBackend, 'start', lambda *_: None)
    monkeypatch.setattr(display_probe, 'display_info', lambda target=None: None)      # not this machine's display
    w = PlayerWindow(settings=QSettings(str(tmp_path / 'player.ini'), QSettings.Format.IniFormat))
    w.calls, w.shown = [], []
    monkeypatch.setattr(type(w.backend), 'connected', property(lambda _: True))
    monkeypatch.setattr(w.backend, 'set', lambda key, value: w.calls.append(('set', key, value)))
    def command(*args):
        w.calls.append(args)
        if args[0] == 'loadfile':       # the backend's own (mpv's answer names no entry here)
            w.backend.load_entry, w.backend.expanded = None, set()
        return len(w.calls)
    monkeypatch.setattr(w.backend, 'command', command)
    monkeypatch.setattr(w, 'show_text', lambda text, *_: w.shown.append(text))
    yield w
    w.up_next_timer.stop()
    w.settings_menu.hide()
    w.close()


@pytest.fixture
def bridged(window, monkeypatch):
    """The window with its connection to YouTube's page (BrowserBridge), and Windows' media controls as stand-ins:
    the session made for the window is ``window.media[-1]`` (its calls, its buttonPressed)."""
    from luxacris import local_shell
    from luxacris.browser_bridge import BrowserBridge
    from test_local_shell import FakeControls
    window.media = []
    monkeypatch.setattr(local_shell, 'SMTC_ENABLED', True)
    monkeypatch.setattr(local_shell, 'media_controls',
                        lambda hwnd: window.media.append(FakeControls(hwnd)) or window.media[-1])
    window.browser_bridge = BrowserBridge(window, name=f'luxacris-unit-{os.getpid()}-{id(window)}')
    return window.browser_bridge


def mpv(w, *messages):
    """mpv's messages, read by the backend as from its pipe, one at a time."""
    for message in messages:
        w.backend.lines.append(json.dumps(message).encode())
        w.backend._dispatch()


def opened(w, address=PAGE):
    w.url.setText(address)
    w.open_source()


def redirected(w, entries=ENTRIES, parent=1):
    """mpv opens the address (entry ``parent``) and its hook replaces it by the page's ``entries``."""
    mpv(w, {'event': 'start-file', 'playlist_entry_id': parent},
        {'event': 'end-file', 'reason': 'redirect', 'playlist_entry_id': parent,
         'playlist_insert_id': entries[0]['id'], 'playlist_insert_num_entries': len(entries)})


def expanded(w, current=0, entries=ENTRIES):
    """mpv expanded the address into ``entries`` (once) and plays entry ``current``."""
    if not {e['id'] for e in entries} <= page_playlist.page_playlist_of(w).ids:
        redirected(w, entries)
    playing(w, current, entries)


def listed(w, current, entries=ENTRIES):
    """mpv's playlist, entry ``current`` its current one."""
    rows = [{**e, **({'current': True, 'playing': True} if i == current else {})} for i, e in enumerate(entries)]
    mpv(w, {'event': 'property-change', 'name': 'playlist', 'data': rows})


def playing(w, current, entries=ENTRIES):
    """mpv starts, lists and loads entry ``current``."""
    entry = entries[current]['id']
    mpv(w, {'event': 'start-file', 'playlist_entry_id': entry})
    listed(w, current, entries)
    mpv(w, {'event': 'file-loaded', 'playlist_entry_id': entry})


def said(w, log):
    """mpv's ytdl hook says ``log``: on mpv's output, and in mpv's log (the window asked for it), in order with
    mpv's events."""
    w.backend._lines('stderr', f'[ytdl_hook] {log}\n'.encode())
    mpv(w, {'event': 'log-message', 'prefix': 'ytdl_hook', 'level': 'error', 'text': f'{log}\n'})


def fails(w, current, log=PRIVATE):
    """mpv starts entry ``current``, yt-dlp says ``log`` and the entry ends with an error."""
    entry = ENTRIES[current]['id']
    mpv(w, {'event': 'start-file', 'playlist_entry_id': entry})
    said(w, log)
    mpv(w, {'event': 'end-file', 'reason': 'error', 'playlist_entry_id': entry, 'file_error': 'loading failed'})


def at_end(w, reached=True):
    mpv(w, {'event': 'property-change', 'name': 'eof-reached', 'data': reached})


def rows(menu):
    return {b.property('title'): b for b in menu.body.findChildren(QPushButton) if b.property('title')}


def all_text(menu):
    return ' '.join(label.text() for label in menu.body.findChildren(QLabel))


def sections(menu):
    """The page's headings and notes (the rows' own labels are inside them)."""
    return [label.text() for label in menu.body.findChildren(QLabel, options=Qt.FindChildOption.FindDirectChildrenOnly)]


def playlist_row(w):
    return [row for row in w.settings_menu.main_rows() if row[0] == 'Playlist']


def settle():
    """The menu's deferred re-render (refresh_picture), and what it defers in turn, have run."""
    for _ in range(3):
        QApplication.processEvents()


def press(w, key):
    code, modifiers = parse(key)
    w.key_action(code, Qt.KeyboardModifier(modifiers))()


def asked(w):
    """The entries the window asked mpv to play (playlist-play-index)."""
    return [call[1] for call in w.calls if call[0] == 'playlist-play-index']


def loads(w):
    return [call for call in w.calls if call[0] == 'loadfile']


def entry_options(w):
    """The last options the window gave mpv's script for the entries of a page's playlist."""
    return [call[2] for call in w.calls if call[:2] == ('set', 'user-data/luxacris/ytdlp')][-1]


def test_a_playlist_address_lists_its_entries_on_the_playlist_page(window):
    w, menu = window, window.settings_menu
    opened(w)
    assert [c[:2] for c in loads(w)] == [('loadfile', PAGE)]
    assert not playlist_row(w)          # a page that has not expanded yet
    expanded(w)
    assert ('Playlist', '1/3', 'playlist-play', 'queue') in menu.main_rows()
    menu.options('queue')
    assert sections(menu) == ["This page's playlist · 3 videos"]          # no files' section here
    entries = rows(menu)
    assert list(entries) == ['Playlist', *TITLES, *CHOICES]                # the page's order, then the choices
    assert entries['Playlist'].property('back')
    assert [(entries[n].property('marked'), entries[n].property('glyph')) for n in TITLES[:2]] == [
        (True, 'play'), (False, 'web')]
    # the page's own title for its playlist heads it once an entry gives it
    mpv(w, {'event': 'property-change', 'name': page_playlist.PAGE_TITLE, 'data': 'Evening walks'})
    menu.options('queue')
    assert '\u2068Evening walks\u2069 · 3 videos' in all_text(menu)
    # a row plays its entry, with the window's yt-dlp options for it
    w.calls.clear()
    rows(menu)['Bridge'].click()
    assert asked(w) == [2] and w.calls.index(('playlist-play-index', 2)) > w.calls.index(
        ('set', 'user-data/luxacris/ytdlp', entry_options(w)))
    playing(w, 2)
    assert ('Playlist', '3/3', 'playlist-play', 'queue') in menu.main_rows()
    # mpv opens an entry itself: the window shows it opening (mpv's script keeps it open at its end, for Up next)
    w.calls.clear()
    mpv(w, {'event': 'start-file', 'playlist_entry_id': 4})
    assert w.loading and w.status.text() == 'Opening video…'
    assert not [c for c in w.calls if 'keep-open' in str(c)]


def test_the_choices_of_what_plays_next_are_kept_as_the_local_player_keeps_them(window, tmp_path):
    """Shuffle, Repeat and Play the next file automatically, on the Playlist page as in the local player, kept in
    the window's settings under the local player's names, and read again by the next window."""
    from luxacris.app import PlayerWindow
    w, menu = window, window.settings_menu
    opened(w)
    expanded(w)
    menu.options('queue')
    assert rows(menu)[AUTOPLAY_TITLE].property('checked') is not False and not w.shuffle and w.repeat == 'off'
    rows(menu)[AUTOPLAY_TITLE].click()
    assert not w.autoplay_next and list(rows(menu))[-3:] == CHOICES      # the page drawn again
    at_end(w)
    assert not w.up_next_active() and not w.up_next_card.counting        # no countdown with it off
    rows(menu)['Shuffle'].click()
    rows(menu)['Repeat'].click()
    assert menu.page == 'repeat' and list(rows(menu)) == ['Repeat', 'Off', 'This video', 'The whole playlist']
    w.calls.clear()
    rows(menu)['This video'].click()
    assert ('set', 'loop-file', 'inf') in w.calls                        # the entry playing repeats
    settings = w.settings
    settings.sync()
    assert (settings.value('library/autoplay', type=bool), settings.value('queue/shuffle', type=bool),
            settings.value('queue/repeat')) == (False, True, 'one')
    again = PlayerWindow(settings=QSettings(str(tmp_path / 'player.ini'), QSettings.Format.IniFormat))
    try:
        assert (again.autoplay_next, again.shuffle, again.repeat) == (False, True, 'one')
    finally:
        again.close()


def test_shuffle_and_repeat_order_the_pages_playlist(window):
    import random
    w = window
    opened(w)
    expanded(w)
    w.shuffler = random.Random(1)       # the others in the order 2, 1
    w.set_shuffle(True)
    press(w, 'Shift+N')
    assert asked(w) == [2]
    playing(w, 2)
    press(w, 'Shift+N')
    assert asked(w) == [2, 1]
    playing(w, 1)
    press(w, 'Shift+N')                 # the order's end
    assert asked(w) == [2, 1] and w.shown[-1] == 'No next video'
    w.set_repeat('all')
    press(w, 'Shift+N')                 # round to the order's start
    assert asked(w) == [2, 1, 0]
    playing(w, 0)
    w.set_shuffle(False)
    press(w, 'Shift+P')                 # the page's order, round to its last
    assert asked(w) == [2, 1, 0, 2]
    playing(w, 2)
    at_end(w)                           # the page's last, with Repeat ▸ The whole playlist
    assert w.up_next_target.name == 'Night walk'


def test_previous_and_next_on_the_bar_follow_the_pages_playlist(window):
    w = window
    shown = lambda: [b.isVisibleTo(w.controls) for b in (w.previous_button, w.next_button)]     # noqa: E731
    assert shown() == [False, False]    # a video alone has no neighbours
    opened(w)
    expanded(w)
    assert shown() == [True, True]
    assert not w.previous_button.isEnabled() and w.previous_button.toolTip() == 'No previous video'
    assert w.next_button.isEnabled() and w.next_button.toolTip() == 'Next: Harbour (Shift+N)'
    w.next_button.click()
    assert asked(w) == [1]
    playing(w, 1)
    assert w.previous_button.toolTip() == 'Previous: Night walk (Shift+P)'
    w.previous_button.click()
    assert asked(w) == [1, 0]
    opened(w, 'https://www.youtube.com/watch?v=singleVideo')
    assert shown() == [False, False]


def test_the_media_keys_and_flyout_go_through_the_windows_playlist(bridged):
    w = bridged.window
    opened(w)
    expanded(w)
    assert ('set_buttons', False, True) in w.media[-1].calls       # Next only
    w.media[-1].buttonPressed.emit('next')      # the flyout's Next, or the media key
    assert asked(w) == [1]
    playing(w, 1)                               # (a session of its own for each video)
    assert ('set_buttons', True, True) in w.media[-1].calls
    w.media[-1].buttonPressed.emit('previous')
    assert asked(w) == [1, 0]
    playing(w, 2)
    assert ('set_buttons', True, False) in w.media[-1].calls


def test_next_and_previous_follow_the_pages_order_on_their_keys(window):
    w = window
    press(w, 'Shift+N')     # nothing open: nothing to say
    assert w.shown == [] and asked(w) == []
    opened(w)
    expanded(w)
    press(w, 'Shift+P')
    assert w.shown[-1] == 'No previous video' and asked(w) == []
    press(w, 'Shift+N')
    assert asked(w) == [1]
    press(w, 'Shift+N')     # a second Next before mpv's playlist shows the first goes on from the one asked
    assert asked(w) == [1, 2]
    playing(w, 2)
    press(w, 'Shift+N')
    assert w.shown[-1] == 'No next video' and asked(w) == [1, 2]
    press(w, 'Shift+P')
    assert asked(w) == [1, 2, 1]


def test_shift_n_asks_the_page_that_owns_the_video(bridged):
    """A video handed over from YouTube's page, which plays what comes next there: Shift+N and Shift+P ask it, as
    the media keys do; only the window's own playlist has none to go to."""
    w, bridge = bridged.window, bridged
    assert bridge.handle({'action': 'open', 'url': 'https://youtu.be/aqz-KE-bpKQ'})['ok']
    mpv(w, {'event': 'start-file', 'playlist_entry_id': 1}, {'event': 'file-loaded', 'playlist_entry_id': 1})
    video = bridge.page_video = bridge._source_video()
    token = bridge.play_id = 'a' * 32
    told = bridge.watcher = io.BytesIO()
    try:
        assert bridge.handle({'action': 'transport', 'video': video, 'playId': token, 'value': ['next']})['ok']
        press(w, 'Shift+N')
        press(w, 'Shift+P')     # the page has no previous one
        assert [json.loads(line)['track'] for line in told.getvalue().splitlines()] == ['next']
        assert w.shown == ['No previous video'] and asked(w) == []
    finally:
        bridge.watcher = None


def test_another_address_has_no_rows_from_the_page_that_played(window, monkeypatch):
    w = window
    monkeypatch.setattr(w.up_next_timer, 'start', lambda interval: None)
    opened(w)
    expanded(w)
    at_end(w)
    assert w.up_next_active()
    opened(w, 'https://www.youtube.com/watch?v=singleVideo')
    assert not w.up_next_active() and not w.up_next_card.counting      # the open takes its place
    assert not playlist_row(w)
    mpv(w, {'event': 'start-file', 'playlist_entry_id': 9}, {'event': 'file-loaded', 'playlist_entry_id': 9})
    at_end(w)
    assert not w.up_next_active() and w.youtube_source() == 'singleVideo'


def test_a_hand_over_takes_the_window_from_its_playlist(bridged):
    """YouTube's page hands a video over while the window's own playlist counts down to its next entry: the hand-over
    plays, with nothing of the window's playlist (rows, Up next, Next)."""
    w, bridge = bridged.window, bridged
    opened(w)
    expanded(w)
    at_end(w)
    assert w.up_next_active() and w.up_next_card.counting
    assert bridge.handle({'action': 'open', 'url': 'https://youtu.be/pageEntry01'})['ok']
    assert not w.up_next_active() and not w.up_next_card.counting and not w.up_next_card.timer.isActive()
    listed(w, 2)            # mpv's playlist of the page before, late
    assert not playlist_row(w) and not page_playlist.page_playlist_of(w).page_entries()
    mpv(w, {'event': 'start-file', 'playlist_entry_id': 9}, {'event': 'file-loaded', 'playlist_entry_id': 9})
    at_end(w)
    assert not w.up_next_active()
    press(w, 'Shift+N')
    assert asked(w) == [] and w.shown[-1] == 'No next video'


def test_the_window_drops_a_hand_overs_sign_in_when_it_opens_its_own(bridged, tmp_path, monkeypatch):
    """The sign-in a hand-over brings is the page's, for its video: an address the viewer opens in the window, and
    that playlist's entries, run without it, and its file goes."""
    from luxacris import signin
    from test_signin import ACCOUNT
    w, bridge = bridged.window, bridged
    write = signin.write
    monkeypatch.setattr(signin, 'write', lambda cookies: write(cookies, tmp_path / 'cookies'))
    assert bridge.handle({'action': 'open', 'url': 'https://youtu.be/aqz-KE-bpKQ', 'cookies': ACCOUNT})['signedIn']
    path = w.signin_file
    assert path.is_file() and 'cookies=' in loads(w)[-1][4]['ytdl-raw-options']
    opened(w)
    assert w.signin_file is None and not path.exists() and not bridge.state()['signedIn']
    assert 'cookies=' not in loads(w)[-1][4]['ytdl-raw-options'] and 'cookies=' not in entry_options(w)['raw']
    expanded(w)
    press(w, 'Shift+N')
    assert asked(w) == [1] and 'cookies=' not in entry_options(w)['raw']


def test_turning_the_sign_in_off_reloads_the_entry_playing(window, tmp_path, monkeypatch):
    from luxacris import signin
    w = window
    opened(w)
    expanded(w, current=1)
    w.position = 37
    w.backend.ytdl_extracted = True
    w.signin_file = tmp_path / 'cookie-file'     # a path only: nothing written or read
    removed = []
    monkeypatch.setattr(signin, 'remove', lambda path: removed.append(path) or True)
    w.calls.clear()
    w.set_signin(None, reload=True)
    assert removed == [tmp_path / 'cookie-file'] and 'cookies=' not in entry_options(w)['raw']
    assert asked(w) == ['current'] and not loads(w)
    assert [c[2]['start'] for c in w.calls if c[:2] == ('set', 'user-data/luxacris/ytdlp-resume')] == [37]
    assert w.status.text() == 'Reloading without your sign-in…'


def test_a_video_of_a_playlist_plays_on_through_its_list(bridged):
    """A YouTube address the viewer gives that names a video of a playlist (watch?v=…&list=…) plays the video,
    then the playlist on from it, as YouTube does: yt-dlp lists it (--yes-playlist), and mpv starts at the video.
    A hand-over names its video alone, a video's address without a playlist stays one video, and another site's
    address is yt-dlp's to read."""
    w, bridge = bridged.window, bridged
    opened(w, 'https://www.youtube.com/watch?v=entryTwo002&list=PLpage')
    raw = loads(w)[-1][4]['ytdl-raw-options']
    assert raw.endswith(',yes-playlist=') and 'yes-playlist' not in entry_options(w)['raw']
    expanded(w, current=1)
    assert ('Playlist', '2/3', 'playlist-play', 'queue') in w.settings_menu.main_rows()
    assert w.position == 0 and w.youtube_resume.video is None   # no YouTube position for an entry
    at_end(w)
    assert w.up_next_target.name == 'Bridge'
    opened(w, 'https://www.youtube.com/watch?v=singleVideo')
    assert 'yes-playlist' not in loads(w)[-1][4]['ytdl-raw-options']
    opened(w, 'https://videos.example.com/watch?v=clip&list=mine')     # another site's: yt-dlp's own choice
    assert 'yes-playlist' not in loads(w)[-1][4]['ytdl-raw-options']
    assert bridge.handle({'action': 'open', 'url': 'https://www.youtube.com/watch?v=aqz-KE-bpKQ&list=PLpage'})['ok']
    assert loads(w)[-1][1] == 'https://www.youtube.com/watch?v=aqz-KE-bpKQ'
    assert 'yes-playlist' not in loads(w)[-1][4]['ytdl-raw-options']


def test_up_next_counts_down_to_the_next_entry(window, monkeypatch):
    w = window
    monkeypatch.setattr(w.up_next_timer, 'start', lambda interval: None)
    w.show()                                    # off-screen, never activated (conftest)
    monkeypatch.setattr(QApplication, 'activeWindow', staticmethod(lambda: w))
    opened(w)
    expanded(w)
    at_end(w)
    assert w.up_next_target.name == 'Harbour' and w.up_next_card.counting and w.plays_next()
    assert w.up_next_card.isVisible() and w.up_next_card.title.text() == 'Harbour'     # on the picture
    assert w.up_next_card.now_button.text() == 'Play now (N)' and w.up_next_card.cancel_button.text() == 'Cancel (Esc)'
    assert w.UP_NEXT_SECONDS == NextMixin.UP_NEXT_SECONDS == 5        # the local player's countdown
    for _ in range(w.UP_NEXT_SECONDS - 1):
        w._up_next_tick()
    assert asked(w) == [] and w.up_next_active() and w.up_next_card.caption.text() == 'Up next in 1 s'
    w._up_next_tick()       # the countdown's end
    assert asked(w) == [1] and not w.up_next_active() and w.plays_next()     # the entry asked, on its way
    playing(w, 1)
    assert not w.plays_next()
    at_end(w)
    press(w, 'N')           # Play Up next now
    assert asked(w) == [1, 2] and not w.up_next_active()
    playing(w, 1)
    at_end(w)
    menu = w.settings_menu
    menu.options('queue')
    rows(menu)['Night walk'].click()        # a row picked during the countdown takes its place
    assert asked(w) == [1, 2, 0] and not w.up_next_active() and not w.up_next_card.counting
    at_end(w, False)
    at_end(w)                               # its end while the entry asked is on its way: no countdown
    assert not w.up_next_active()
    playing(w, 0)
    at_end(w, False)
    left = []
    monkeypatch.setattr(w, 'exit_fullscreen', lambda: left.append(True))
    at_end(w)
    w.escape()              # Esc cancels it: the window stays at the end, and in full screen
    assert not w.up_next_active() and w.shown[-1] == 'Autoplay cancelled' and asked(w) == [1, 2, 0] and not left
    w.escape()              # the next Esc leaves full screen
    assert left == [True]
    at_end(w, False)
    at_end(w)
    said = len(w.shown)
    at_end(w, False)        # a seek back: the video plays again, Up next goes without a word
    assert not w.up_next_active() and len(w.shown) == said and asked(w) == [1, 2, 0]
    mpv(w, {'event': 'start-file', 'playlist_entry_id': 4})     # mpv opens another itself (a reload)
    at_end(w)                               # an end while nothing is loaded: no countdown
    assert not w.loaded and not w.up_next_active()


def test_up_next_gives_way_to_a_file_asked_for(window, tmp_path, monkeypatch):
    """A file the viewer asks for is looked at before it opens (a slow drive): Up next goes at once, and does not
    count while it is looked at; once the look fails, nothing is on its way."""
    w = window
    film = tmp_path / 'film.mkv'
    film.touch()
    looks = []

    def looked_at(name, work, deliver, **kwargs):     # the look goes on until the test ends it
        w._opener.pending = (name, deliver, None)
        looks.append(kwargs['failed'])
    monkeypatch.setattr(w._opener, 'start', looked_at)
    opened(w)
    expanded(w)
    at_end(w)
    assert w.up_next_active()
    opened(w, str(film))
    assert not w.up_next_active() and not w.up_next_card.counting and w.open_on_its_way()
    at_end(w, False)
    at_end(w)
    assert not w.up_next_active() and w.plays_next() and asked(w) == []
    w._opener.pending = None
    looks[-1]()                 # it could not be opened
    assert not w.open_on_its_way() and not w.plays_next()


def test_an_entry_asked_for_plays_from_its_start(window):
    """mpv pauses a video at its end (keep-open), and a pause carries over to the next file: an entry asked for
    (Next, Previous, a row, Up next) plays from its start, as a video opened does; one mpv opens itself (the page's
    first, the next after a failure) keeps the pause as it is."""
    w = window
    opened(w)
    expanded(w)
    mpv(w, {'event': 'property-change', 'name': 'pause', 'data': True})
    assert w.paused and not [c for c in w.calls if c[:2] == ('set', 'pause')]
    w.calls.clear()
    press(w, 'Shift+N')
    mpv(w, {'event': 'start-file', 'playlist_entry_id': 3})     # a reload asked before it, which mpv starts first
    assert not [c for c in w.calls if c[:2] == ('set', 'pause')] and w.paused      # not the one still playing
    mpv(w, {'event': 'start-file', 'playlist_entry_id': 4})
    assert ('set', 'pause', False) in w.calls and not w.paused
    mpv(w, {'event': 'property-change', 'name': 'pause', 'data': True})
    w.calls.clear()
    mpv(w, {'event': 'start-file', 'playlist_entry_id': 5})     # mpv's own: after the one before failed
    assert not [c for c in w.calls if c[:2] == ('set', 'pause')] and w.paused


def test_the_open_playlist_page_follows_what_plays(window, monkeypatch):
    w, menu = window, window.settings_menu
    opened(w)
    redirected(w)
    menu.options('queue')
    menu.show()
    revealed = []
    monkeypatch.setattr(menu.scroll, 'reveal', lambda row: revealed.append(row.property('title')))
    try:
        assert 'Night walk' not in rows(menu)      # mpv has not named the entries yet
        mpv(w, {'event': 'property-change', 'name': 'playlist', 'data': [{**ENTRIES[0], 'current': True},
                                                                         *ENTRIES[1:]]})
        settle()
        assert list(rows(menu)) == ['Playlist', *TITLES, *CHOICES] and revealed[-1] == 'Night walk'
        press(w, 'Shift+N')
        mpv(w, {'event': 'start-file', 'playlist_entry_id': 4})
        settle()
        assert rows(menu)['Harbour'].accessibleName() == 'Harbour Opening…' and revealed[-1] == 'Harbour'
        listed(w, 1)
        settle()
        assert rows(menu)['Harbour'].accessibleName() == 'Harbour Opening…'
        mpv(w, {'event': 'file-loaded', 'playlist_entry_id': 4})
        settle()
        assert [rows(menu)[n].accessibleName() for n in TITLES[:2]] == list(TITLES[:2])
        assert [rows(menu)[n].property('marked') for n in TITLES[:2]] == [False, True]
        mpv(w, {'event': 'property-change', 'name': page_playlist.PAGE_TITLE, 'data': 'Evening walks'})
        settle()
        assert '\u2068Evening walks\u2069 · 3 videos' in all_text(menu)
    finally:
        menu.hide()


def test_a_list_file_on_disk_opened_here_is_no_pages_playlist(window, tmp_path):
    """A page's playlist is a web address's: a list file on the disk opened in the window, whose entries mpv opens
    itself, has no Playlist rows, keys or Up next here."""
    w = window
    listed_file = tmp_path / 'list.m3u'
    listed_file.write_text('a.mp4\nb.mp4\n', encoding='utf-8')
    opened(w, str(listed_file))
    for _ in range(500):            # a file is looked at first
        if loads(w):
            break
        QTest.qWait(10)
    assert [c[1] for c in loads(w)] == [str(listed_file)]
    expanded(w, entries=[{'filename': str(tmp_path / name), 'id': 3 + n, 'title': name,
                          'playlist-path': str(listed_file)} for n, name in enumerate(('a.mp4', 'b.mp4'))])
    at_end(w)
    assert not playlist_row(w) and not w.up_next_active()


def test_the_last_entry_ends_as_a_video_does(window):
    w = window
    opened(w)
    expanded(w, 2)
    at_end(w)
    assert not w.up_next_active() and not w.plays_next() and asked(w) == []
    assert w.status.text() == 'End of video · seek backward to replay'


def test_an_entry_that_fails_says_why_and_the_next_one_plays(window, monkeypatch):
    w, menu = window, window.settings_menu
    notes = []
    monkeypatch.setattr(w.backend, 'note', lambda message, *quoted: notes.append(message.format(*quoted)))
    opened(w)
    redirected(w)
    fails(w, 0)
    assert w.error_banner.isHidden()
    assert w.shown[-1] == 'Could not open this entry: The video is private. · the next one opens'
    assert notes == ['Player: playlist entry not opened: The video is private.']
    playing(w, 1)
    menu.options('queue')
    assert rows(menu)['Night walk'].accessibleName() == 'Night walk Failed · The video is private.'
    rows(menu)['Night walk'].click()        # asked again: its failure is the last try's
    menu.options('queue')
    assert rows(menu)['Night walk'].accessibleName() == 'Night walk'
    playing(w, 0)
    # the last entry: the window says why, as for a video of its own, and its list goes for good
    fails(w, 2, REMOVED)
    assert not w.error_banner.isHidden() and w.error_banner.message() == 'The video was removed or does not exist.'
    assert len(notes) == 1 and not playlist_row(w)
    listed(w, 2)                            # mpv's playlist, late
    mpv(w, {'event': 'property-change', 'name': page_playlist.PAGE_TITLE, 'data': 'Evening walks'})
    assert not playlist_row(w) and not page_playlist.page_playlist_of(w).page_title
    # the same page opened again: nothing of the last time
    opened(w)
    expanded(w, 1)
    menu.options('queue')
    assert [rows(menu)[n].accessibleName() for n in TITLES] == list(TITLES)


@pytest.mark.parametrize('log,words', [
    (BOT, backend_module.BOT_CHECK),
    (AGE, 'Could not open the video: loading failed. See Playback log for details.'),
    (PRIVATE, 'The video is private.'),
    (UPCOMING, 'Could not open the video: loading failed. See Playback log for details.'),
], ids=['bot', 'age', 'private', 'upcoming'])
def test_an_entrys_failure_is_said_in_the_windows_words(window, log, words):
    """An entry's row and the picture say what the window's banner says of the same failure for a video of its own
    (playback_error): never a place of the local player's menus."""
    w = window
    opened(w)
    redirected(w)
    fails(w, 0, log)
    assert w.shown[-1] == f'Could not open this entry: {words} · the next one opens'
    assert '▸' not in w.shown[-1]


def test_a_later_entrys_failure_says_its_own_reason(window):
    """Each entry mpv opens reads its own lines of mpv's log, in order with mpv's events: not an earlier entry's,
    nor a later one's that mpv's output, which can run ahead of its events, already holds."""
    w = window
    opened(w)
    redirected(w)
    w.backend._lines('stderr', f'[ytdl_hook] {REMOVED}\n'.encode())    # the next entry's, already on mpv's output
    fails(w, 0, PRIVATE)
    fails(w, 1, REMOVED)
    assert w.shown == ['Could not open this entry: The video is private. · the next one opens',
                       'Could not open this entry: The video was removed or does not exist. · the next one opens']


def test_a_protected_session_keeps_an_entrys_id_out_of_the_logs(window, monkeypatch):
    """A private window's hand-off protects the window; a playlist address entered then (no video ID) keeps the
    protection (PRIVACY.md). An entry that fails: its ID stays out of the automatic log and the Playback log, which
    still say that it failed."""
    w = window
    journaled, shown = [], []
    monkeypatch.setattr(w.backend, '_journal', journaled.append)
    w.backend.diagnostic.connect(shown.append)
    w.journal.select('privVideo01')             # the private hand-off's protection
    opened(w)                                   # a playlist address typed in: no video ID, the protection stays
    assert w.journal.private_video == 'privVideo01'
    redirected(w)
    fails(w, 0, UPCOMING)
    assert not [line for line in journaled + shown if 'entryOne001' in line]
    assert [line for line in journaled if line.startswith('Player: playlist entry not opened: ')]


def test_each_entry_is_a_video_of_its_own(window):
    """At an entry's start the window forgets the last one's tracks, qualities and chapters, and takes yt-dlp's
    answer for the entry that plays (not the page's address, which names no video)."""
    w = window
    opened(w)
    expanded(w)
    assert w.youtube_source() == 'entryOne001' and w.playing_source() == ENTRIES[0]['filename']
    w.chapters, w.audio_language, w.position, w.duration = [{'title': 'Old', 'start': 0}], 'de', 42.0, 60.0
    w.set_qualities([{'value': 0, 'label': 'Auto'}, {'value': 1080, 'label': '1080p'}])
    mpv(w, {'event': 'start-file', 'playlist_entry_id': 4})
    assert (w.chapters, w.audio_language, w.position, w.duration, w.quality.count()) == ([], None, 0.0, 0, 1)
    preview = {'recorded': True, 'chapters': [{'title': 'Intro', 'start': 0.0}], 'audio': [], 'storyboard': None,
               'qualities': ([{'value': 0, 'label': 'Auto'}, {'value': 720, 'label': '720p'}], {720: 720})}
    w._event({'event': 'property-change', 'name': 'storyboard', 'data': {**preview, 'video': 'entryOne001'}})
    assert w.chapters == [] and w.quality.count() == 1          # the last entry's answer, late: not this one's
    w._event({'event': 'property-change', 'name': 'storyboard', 'data': {**preview, 'video': 'entryTwo002'}})
    assert w.chapters == preview['chapters'] and w.quality.itemText(1) == '720p'


def test_a_quality_change_opens_the_entry_again_where_it_is(window):
    w = window
    opened(w)
    expanded(w)
    press(w, 'Shift+N')                 # asked for, it started playing
    playing(w, 1)
    mpv(w, {'event': 'property-change', 'name': 'pause', 'data': True})      # then the viewer paused it
    w.position = 30.5
    w.audio_language = 'de'
    w.calls.clear()
    w.quality_preference = 720
    w.url.setText(w.source)
    w.open_source(resume=True, status='Changing resolution…')
    assert not loads(w)                 # not the page again, from its first entry
    resume = next(c[2] for c in w.calls if c[:2] == ('set', 'user-data/luxacris/ytdlp-resume'))
    assert resume['entry'] == 4 and resume['start'] == 30.5 and 'height<=?720' in resume['format']
    assert 'bestaudio[language=de]' in resume['format']          # its track goes on
    assert ('playlist-play-index', 'current') in w.calls
    mpv(w, {'event': 'start-file', 'playlist_entry_id': 4})
    assert w.status.text() == 'Changing resolution…' and w.audio_language == 'de'     # the same video
    assert w.paused and ('set', 'pause', False) not in w.calls                      # paused as it was
    mpv(w, {'event': 'start-file', 'playlist_entry_id': 5})
    assert w.status.text() == 'Opening video…' and w.audio_language is None            # the next is another


def test_the_entries_get_the_windows_yt_dlp_options(window, monkeypatch):
    """mpv opens a page's entries itself, without the loadfile's options: mpv_scripts/ytdlp_addresses.lua gives
    them the window's, sent before each open: Quality's choice for a new video (YouTube's default track), the
    sign-in, and only to entries (an address the window opens has its own)."""
    from luxacris import local_ytdlp
    w = window
    assert f'--script={local_ytdlp.SCRIPT}' in w.mpv_arguments()
    w.quality_preference = 1080
    opened(w)
    load = loads(w)[-1]
    state = entry_options(w)
    assert w.calls.index(('set', 'user-data/luxacris/ytdlp', state)) < w.calls.index(load)
    assert state == {'format': load[4]['ytdl-format'], 'raw': load[4]['ytdl-raw-options'][:-len(',yes-playlist=')],
                     'signed': '', 'sites': [], 'aid': 'auto', 'entries': True}
    expanded(w)
    w.audio_language = 'de'                 # a track picked in this entry
    monkeypatch.setattr(w, 'signin_file', 'C:\\cookies.txt')
    w.calls.clear()
    press(w, 'Shift+N')
    state = entry_options(w)
    assert state['format'] == load[4]['ytdl-format'] and 'language=de' not in state['format']
    assert 'cookies=%14%C:\\cookies.txt' in state['raw'] and asked(w) == [1]


def test_closing_the_window_ends_up_next(window):
    w = window
    opened(w)
    expanded(w)
    at_end(w)
    assert w.up_next_timer.isActive() and w.up_next_card.timer.isActive()
    w.close()
    assert not w.up_next_timer.isActive() and not w.up_next_card.timer.isActive()     # nothing opens after it
