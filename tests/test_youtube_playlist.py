# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""A page's playlist in the YouTube player's own window (luxacris.page_playlist, player_next): a playlist address
opened there plays its entries in order with a row each on the Playlist page, as the local player does, with its
words, keys and Up next; each entry is a video of its own for the window, and gets the window's yt-dlp options.
mpv and its ytdl hook are stand-ins here (the backend's messages as mpv sends them); test_youtube_playlist_mpv
runs them for real."""
import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from luxacris import page_playlist
from luxacris.local_keys import parse
from luxacris.player_next import NextMixin
from isolation import require_isolated

PAGE = 'https://www.youtube.com/playlist?list=PLpage'
IDS = ('entryOne001', 'entryTwo002', 'entryThre03')
ENTRIES = [{'filename': f'https://www.youtube.com/watch?v={video}', 'id': 3 + n, 'title': f'Entry {n + 1}',
            'playlist-path': PAGE} for n, video in enumerate(IDS)]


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
    monkeypatch.setattr(w.backend, 'command', lambda *args: w.calls.append(args) or len(w.calls))
    monkeypatch.setattr(w, 'show_text', lambda text, *_: w.shown.append(text))
    yield w
    w.up_next_timer.stop()
    w.settings_menu.hide()
    w.close()


def opened(w, address=PAGE):
    w.url.setText(address)
    w.open_source()


def expanded(w, current=0, entries=ENTRIES, parent=1):
    """mpv's hook replaced the address (entry ``parent``) by the page's ``entries``, and mpv plays entry
    ``current`` (the backend's own records, then mpv's messages, as test_local_addresses.expanded)."""
    ids = [e['id'] for e in entries]
    if not w.backend.expanded:
        w.backend.expanded = set(ids)
        w._event({'event': 'end-file', 'reason': 'redirect', 'playlist_entry_id': parent, 'inserted_ids': ids})
    playing(w, current, entries)


def playing(w, current, entries=ENTRIES):
    """mpv starts, lists and loads entry ``current``."""
    rows = [{**e, **({'current': True, 'playing': True} if i == current else {})} for i, e in enumerate(entries)]
    w.backend.current_entry = rows[current]['id']
    w._event({'event': 'start-file', 'playlist_entry_id': rows[current]['id']})
    w._event({'event': 'property-change', 'name': 'playlist', 'data': rows})
    w._event({'event': 'file-loaded', 'playlist_entry_id': rows[current]['id']})


def at_end(w, reached=True):
    w._event({'event': 'property-change', 'name': 'eof-reached', 'data': reached})


def rows(menu):
    return {b.property('title'): b for b in menu.body.findChildren(QPushButton) if b.property('title')}


def all_text(menu):
    return ' '.join(label.text() for label in menu.body.findChildren(QLabel))


def sections(menu):
    """The page's headings and notes (the rows' own labels are inside them)."""
    return [label.text() for label in menu.body.findChildren(QLabel, options=Qt.FindChildOption.FindDirectChildrenOnly)]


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


def entry_options(w):
    """The last options the window gave mpv's script for the entries of a page's playlist."""
    return [call[2] for call in w.calls if call[:2] == ('set', 'user-data/luxacris/ytdlp')][-1]


def test_a_playlist_address_lists_its_entries_on_the_playlist_page(window):
    w, menu = window, window.settings_menu
    opened(w)
    assert [c[:2] for c in w.calls if c[0] == 'loadfile'] == [('loadfile', PAGE)]
    assert not [row for row in menu.main_rows() if row[0] == 'Playlist']         # a page that has not expanded yet
    expanded(w)
    assert ('Playlist', '1/3', 'playlist-play', 'queue') in menu.main_rows()
    menu.options('queue')
    assert sections(menu) == ["This page's playlist · 3 videos"]          # no files' section here
    entries = rows(menu)
    assert list(entries)[1:] == ['Entry 1', 'Entry 2', 'Entry 3']                 # below the back row, Playlist
    assert entries['Playlist'].property('back')
    assert [(entries[n].property('marked'), entries[n].property('glyph')) for n in ('Entry 1', 'Entry 2')] == [
        (True, 'play'), (False, 'web')]
    # the page's own title for its playlist heads it once an entry gives it
    w._event({'event': 'property-change', 'name': page_playlist.PAGE_TITLE, 'data': 'Evening walks'})
    menu.options('queue')
    assert '\u2068Evening walks\u2069 · 3 videos' in all_text(menu)
    # a row plays its entry, with the window's yt-dlp options for it
    w.calls.clear()
    rows(menu)['Entry 3'].click()
    assert asked(w) == [2] and w.calls.index(('playlist-play-index', 2)) > w.calls.index(
        ('set', 'user-data/luxacris/ytdlp', entry_options(w)))
    playing(w, 2)
    assert ('Playlist', '3/3', 'playlist-play', 'queue') in menu.main_rows()
    # mpv opens an entry itself: the window shows it opening and keeps it at its end, for Up next
    w.calls.clear()
    w._event({'event': 'start-file', 'playlist_entry_id': 4})
    assert w.loading and w.status.text() == 'Opening video…'
    assert ('set', 'file-local-options/keep-open', 'always') in w.calls


def test_another_address_has_no_rows_from_the_page_that_played(window, monkeypatch):
    w, menu = window, window.settings_menu
    monkeypatch.setattr(w.up_next_timer, 'start', lambda interval: None)
    opened(w)
    expanded(w)
    at_end(w)
    assert w.up_next_active()
    opened(w, 'https://www.youtube.com/watch?v=singleVideo')
    assert not w.up_next_active() and not w.up_next_card.counting      # the open takes its place
    assert not [row for row in menu.main_rows() if row[0] == 'Playlist']
    w.backend.expanded = set()          # the backend's own at loadfile
    w.backend.current_entry = 9
    w._event({'event': 'start-file', 'playlist_entry_id': 9})
    w._event({'event': 'file-loaded', 'playlist_entry_id': 9})
    at_end(w)
    assert not w.up_next_active() and w.youtube_source() == 'singleVideo'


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


def test_up_next_counts_down_to_the_next_entry(window, monkeypatch):
    w = window
    monkeypatch.setattr(w.up_next_timer, 'start', lambda interval: None)
    w.show()                                    # off-screen, never activated (conftest)
    monkeypatch.setattr(QApplication, 'activeWindow', staticmethod(lambda: w))
    opened(w)
    expanded(w)
    at_end(w)
    assert w.up_next_target.name == 'Entry 2' and w.up_next_card.counting and w.plays_next()
    assert w.up_next_card.isVisible() and w.up_next_card.title.text() == 'Entry 2'     # on the picture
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
    rows_page = w.settings_menu
    rows_page.options('queue')
    rows(rows_page)['Entry 1'].click()      # a row picked during the countdown takes its place
    assert asked(w) == [1, 2, 0] and not w.up_next_active() and not w.up_next_card.counting
    at_end(w, False)
    at_end(w)                               # its end while the entry asked is on its way: no countdown
    assert not w.up_next_active()
    playing(w, 1)
    at_end(w, False)
    at_end(w)
    w.escape()              # Esc cancels it: the window stays at the end
    assert not w.up_next_active() and w.shown[-1] == 'Autoplay cancelled' and asked(w) == [1, 2, 0]
    at_end(w, False)
    at_end(w)
    said = len(w.shown)
    at_end(w, False)        # a seek back: the video plays again, Up next goes without a word
    assert not w.up_next_active() and len(w.shown) == said and asked(w) == [1, 2, 0]


def test_an_entry_asked_for_plays_from_its_start(window):
    """mpv pauses a video at its end (keep-open), and a pause carries over to the next file: an entry asked for
    (Next, Previous, a row, Up next) plays from its start, as a video opened does; one mpv opens itself (the page's
    first, the next after a failure) keeps the pause as it is."""
    w = window
    opened(w)
    expanded(w)
    w._event({'event': 'property-change', 'name': 'pause', 'data': True})
    assert w.paused and not [c for c in w.calls if c[:2] == ('set', 'pause')]
    w.calls.clear()
    press(w, 'Shift+N')
    w._event({'event': 'start-file', 'playlist_entry_id': 3})       # a reload asked before it, which mpv starts first
    assert not [c for c in w.calls if c[:2] == ('set', 'pause')] and w.paused
    assert not [c for c in w.calls if c[:2] == ('set', 'pause')] and w.paused      # not the one still playing
    w._event({'event': 'start-file', 'playlist_entry_id': 4})
    assert ('set', 'pause', False) in w.calls and not w.paused
    w._event({'event': 'property-change', 'name': 'pause', 'data': True})
    w.calls.clear()
    w._event({'event': 'start-file', 'playlist_entry_id': 5})       # mpv's own: after the one before failed
    assert not [c for c in w.calls if c[:2] == ('set', 'pause')] and w.paused


def test_the_open_playlist_page_follows_what_plays(window, monkeypatch):
    w, menu = window, window.settings_menu
    opened(w)
    w.backend.expanded = {3, 4, 5}
    w._event({'event': 'end-file', 'reason': 'redirect', 'playlist_entry_id': 1, 'inserted_ids': [3, 4, 5]})
    menu.options('queue')
    menu.show()
    revealed = []
    monkeypatch.setattr(menu.scroll, 'reveal', lambda row: revealed.append(row.property('title')))
    try:
        assert 'Entry 1' not in rows(menu)      # mpv has not named the entries yet
        w._event({'event': 'property-change', 'name': 'playlist', 'data': [{**ENTRIES[0], 'current': True},
                                                                           *ENTRIES[1:]]})
        settle()
        assert list(rows(menu))[1:] == ['Entry 1', 'Entry 2', 'Entry 3'] and revealed[-1] == 'Entry 1'
        press(w, 'Shift+N')
        w.backend.current_entry = 4
        w._event({'event': 'start-file', 'playlist_entry_id': 4})
        settle()
        assert rows(menu)['Entry 2'].accessibleName() == 'Entry 2 Opening…' and revealed[-1] == 'Entry 2'
        w._event({'event': 'property-change', 'name': 'playlist', 'data': [
            ENTRIES[0], {**ENTRIES[1], 'current': True}, ENTRIES[2]]})
        settle()
        assert rows(menu)['Entry 2'].accessibleName() == 'Entry 2 Opening…'
        w._event({'event': 'file-loaded', 'playlist_entry_id': 4})
        settle()
        assert [rows(menu)[n].accessibleName() for n in ('Entry 1', 'Entry 2')] == ['Entry 1', 'Entry 2']
        assert [rows(menu)[n].property('marked') for n in ('Entry 1', 'Entry 2')] == [False, True]
        w._event({'event': 'property-change', 'name': page_playlist.PAGE_TITLE, 'data': 'Evening walks'})
        settle()
        assert '\u2068Evening walks\u2069 · 3 videos' in all_text(menu)
    finally:
        menu.hide()


def test_a_list_file_opened_here_is_no_pages_playlist(window, tmp_path):
    """A page's playlist is a web address's: a list file opened in the window, whose entries mpv opens itself,
    has no Playlist rows, keys or Up next here."""
    w = window
    listed = tmp_path / 'list.m3u'
    listed.write_text('a.mp4\nb.mp4\n', encoding='utf-8')
    opened(w, str(listed))
    assert [c[1] for c in w.calls if c[0] == 'loadfile'] == [str(listed)]
    expanded(w, entries=[{'filename': str(tmp_path / name), 'id': 3 + n, 'title': name, 'playlist-path': str(listed)}
                         for n, name in enumerate(('a.mp4', 'b.mp4'))])
    at_end(w)
    assert not [row for row in w.settings_menu.main_rows() if row[0] == 'Playlist'] and not w.up_next_active()


def test_the_last_entry_ends_as_a_video_does(window):
    w = window
    opened(w)
    expanded(w, 2)
    at_end(w)
    assert not w.up_next_active() and not w.plays_next() and asked(w) == []
    assert w.status.text() == 'End of video · seek backward to replay'


def test_an_entry_that_fails_says_why_and_the_next_one_plays(window, monkeypatch):
    w, menu = window, window.settings_menu
    monkeypatch.setattr(w.backend, 'failure_found', lambda: ('private', 'The video is private.'))
    notes = []
    monkeypatch.setattr(w.backend, 'note', notes.append)
    opened(w)
    expanded(w)
    w._event({'event': 'end-file', 'reason': 'error', 'playlist_entry_id': 3, 'file_error': 'loading failed'})
    assert w.error_banner.isHidden()
    assert w.shown[-1] == 'Could not open this entry: The video is private. · the next one opens'
    assert notes == ['Player: playlist entry not opened: The video is private.']
    playing(w, 1)
    menu.options('queue')
    assert rows(menu)['Entry 1'].accessibleName() == 'Entry 1 Failed · The video is private.'
    # the last entry: the window says why, as for a video of its own, and its list goes
    w._event({'event': 'end-file', 'reason': 'error', 'playlist_entry_id': 5, 'file_error': 'loading failed'})
    assert not w.error_banner.isHidden() and w.error_banner.message().startswith('Could not open the video')
    assert len(notes) == 1 and not [row for row in menu.main_rows() if row[0] == 'Playlist']


def test_each_entry_is_a_video_of_its_own(window):
    """At an entry's start the window forgets the last one's tracks, qualities and chapters, and takes yt-dlp's
    answer for the entry that plays (not the page's address, which names no video)."""
    w = window
    opened(w)
    expanded(w)
    assert w.youtube_source() == 'entryOne001' and w.playing_source() == ENTRIES[0]['filename']
    w.chapters, w.audio_language, w.position, w.duration = [{'title': 'Old', 'start': 0}], 'de', 42.0, 60.0
    w.set_qualities([{'value': 0, 'label': 'Auto'}, {'value': 1080, 'label': '1080p'}])
    w._event({'event': 'start-file', 'playlist_entry_id': 4})
    w.backend.current_entry = 4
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
    w._event({'event': 'property-change', 'name': 'pause', 'data': True})      # then the viewer paused it
    w.position = 30.5
    w.audio_language = 'de'
    w.calls.clear()
    w.quality_preference = 720
    w.url.setText(w.source)
    w.open_source(resume=True, status='Changing resolution…')
    assert not [c for c in w.calls if c[0] == 'loadfile']        # not the page again, from its first entry
    resume = next(c[2] for c in w.calls if c[:2] == ('set', 'user-data/luxacris/ytdlp-resume'))
    assert resume['entry'] == 4 and resume['start'] == 30.5 and 'height<=?720' in resume['format']
    assert 'bestaudio[language=de]' in resume['format']          # its track goes on
    assert ('playlist-play-index', 'current') in w.calls
    w._event({'event': 'start-file', 'playlist_entry_id': 4})
    assert w.status.text() == 'Changing resolution…' and w.audio_language == 'de'     # the same video
    assert w.paused and ('set', 'pause', False) not in w.calls                      # paused as it was
    w._event({'event': 'start-file', 'playlist_entry_id': 5})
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
    load = next(c for c in w.calls if c[0] == 'loadfile')
    state = entry_options(w)
    assert w.calls.index(('set', 'user-data/luxacris/ytdlp', state)) < w.calls.index(load)
    assert state == {'format': load[4]['ytdl-format'], 'raw': load[4]['ytdl-raw-options'], 'signed': '',
                     'sites': [], 'aid': 'auto', 'entries': True}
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
    assert w.up_next_timer.isActive()
    w.close()
    assert not w.up_next_timer.isActive()       # nothing opens after the window has gone


def test_an_entrys_failure_is_said_in_yt_dlps_words():
    """The reason an entry's row and the picture give: what yt-dlp said, as the player reads it for an address it
    could not open (the YouTube player's yt-dlp and Deno), else that it could not be loaded."""
    from luxacris.backend import MpvBackend
    from luxacris.page_playlist import PagePlaylistFeature
    QApplication.instance() or QApplication([])
    backend = MpvBackend()
    backend.last_log = ("[ytdl_hook] ERROR: [youtube] entryOne001: Private video. Sign in if you've been granted "
                        'access to this video\n')
    assert backend.failure_found() == ('private', 'The video is private.')

    class Window:
        def __init__(self):
            self.backend, self.shown = backend, []
            backend.note = lambda text: self.shown.append(text)

        def show_text(self, text, *_):
            self.shown.append(text)

        def page_playlist_changed(self):
            pass
    window = Window()
    page = PagePlaylistFeature(window)
    page.entry_not_opened(4, None)
    assert page.failures == {4: 'it could not be loaded'} and window.shown == [
        'Could not open this entry: it could not be loaded · the next one opens',
        'Player: playlist entry not opened: it could not be loaded']
