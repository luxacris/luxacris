# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""A page's playlist in the YouTube player's own window against a real mpv and its ytdl hook. Run with
LUXACRIS_INTEGRATION=1 on Windows.

A stand-in for yt-dlp (tests/ytdlp_stub.py, through LUXACRIS_YT_DLP) lists a page of two entries and answers each
entry with an 8 s HLS stream the test makes with ffmpeg and serves on 127.0.0.1 (tests/stream_server.py; nothing
leaves the machine); it records what mpv's hook asked it. The window stays off-screen and never takes focus
(conftest); mpv runs with --ao=null, so nothing is heard.
"""
import json
import os
import sys

import pytest
from PySide6.QtCore import QSettings

from luxacris import page_playlist
from conftest import background_window, styled_app
from test_player import wait_until
from test_youtube_audio_mpv import STUB, served  # noqa: F401 (served: a fixture)
import stream_server
from luxacris import youtube_audio

pytestmark = pytest.mark.integration


@pytest.fixture(scope='module')
def server(tmp_path_factory):
    if stream_server.ffmpeg() is None:
        pytest.skip('no ffmpeg to make the streams')
    folder = tmp_path_factory.mktemp('streams')
    stream_server.make_vod(folder)
    served = stream_server.Server(folder)
    yield served
    served.close()


@pytest.fixture
def window(server, tmp_path, monkeypatch):
    """The YouTube window on a real mpv, its yt-dlp the stand-in: (window, the address its listing page has, the
    stand-in's runs)."""
    from luxacris.app import PlayerWindow
    address = server.address
    stub = tmp_path / 'yt-dlp.cmd'
    record = tmp_path / 'runs.jsonl'
    stub.write_text(f'@"{sys.executable}" -I "{STUB}" "{record}" "{address}/v432/index.m3u8" %*\r\n',
                    encoding='ascii')
    monkeypatch.setenv('LUXACRIS_YT_DLP', str(stub))
    arguments = PlayerWindow.mpv_arguments
    monkeypatch.setattr(PlayerWindow, 'mpv_arguments', lambda self: [*arguments(self), '--ao=null'])
    app = styled_app()
    settings = QSettings(str(tmp_path / 'player.ini'), QSettings.Format.IniFormat)
    settings.setValue('rescale', False)
    w = PlayerWindow(settings=settings)
    background_window(w)
    try:
        wait_until(app, lambda: w.backend.connected, 30)
        yield w, address, record
    finally:
        w.close()
        app.processEvents()


@pytest.fixture
def dubbed(served, tmp_path, monkeypatch):  # noqa: F811
    """The YouTube window on a real mpv, its yt-dlp the stand-in answering each video with a picture and two
    sounds, English (the original, YouTube's default) and German (test_youtube_audio_mpv's)."""
    from luxacris.app import PlayerWindow
    address, _ = served
    stub = tmp_path / 'yt-dlp.cmd'
    stub.write_text(f'@"{sys.executable}" -I "{STUB}" "{tmp_path / "runs.jsonl"}" "{address}/video.mp4" %*\r\n',
                    encoding='ascii')
    monkeypatch.setenv('LUXACRIS_YT_DLP', str(stub))
    arguments = PlayerWindow.mpv_arguments
    monkeypatch.setattr(PlayerWindow, 'mpv_arguments', lambda self: [*arguments(self), '--ao=null'])
    app = styled_app()
    settings = QSettings(str(tmp_path / 'player.ini'), QSettings.Format.IniFormat)
    settings.setValue('rescale', False)
    w = PlayerWindow(settings=settings)
    background_window(w)
    try:
        wait_until(app, lambda: w.backend.connected, 30)
        yield w
    finally:
        w.close()
        app.processEvents()


def runs(record):
    """The addresses mpv's hook asked the stand-in for, with the format it gave each (its --format)."""
    found = []
    for line in record.read_text(encoding='utf-8').splitlines() if record.is_file() else ():
        args = json.loads(line)
        if '--version' not in args:
            found.append((args[-1], args[args.index('--format') + 1] if '--format' in args else None))
    return found


def asked(record):
    """The arguments of each run mpv's hook made of the stand-in."""
    lines = record.read_text(encoding='utf-8').splitlines() if record.is_file() else ()
    return [args for args in map(json.loads, lines) if '--version' not in args]


def playing(w, title):
    """The entry titled ``title`` has started and loaded in the window, and mpv's playlist says it plays (mpv's
    playlist names the entry asked for at once, before the entry before it ends)."""
    page = page_playlist.page_playlist_of(w)
    entries, at = page.page_entries(), page.current_index()
    return (w.loaded and not w.loading and at is not None and entries[at].title == title and page.asked is None
            and w.backend.current_entry == entries[at].id)


def query(w, prop):
    got = []
    w.query(prop, got.append)
    wait_until(styled_app(), lambda: got, 10)
    return got[0]


def test_a_pages_playlist_plays_in_order_with_its_list_and_up_next(window):
    w, address, record = window
    app = styled_app()
    page = page_playlist.page_playlist_of(w)
    port = address.rsplit(':', 1)[1]
    w.url.setText(f'http://127.0.0.1:{port}/watch?list=pl')
    w.open_source()
    wait_until(app, lambda: playing(w, 'Entry 1'), 60)
    assert [e.title for e in page.page_entries()] == ['Entry 1', 'Entry 2']
    assert ('Playlist', '1/2', 'playlist-play', 'queue') in w.settings_menu.main_rows()
    # The page listed once, then its entry, which ran with the window's format (the script's: loadfile's options
    # never reach an entry mpv opens itself), kept open at its end for Up next
    listing, entry = runs(record)
    fresh = w.load_options(0, False)['ytdl-format']
    assert listing[0].endswith('list=pl') and entry == (f'http://localhost:{port}/watch?v=e1', fresh)
    assert query(w, 'file-local-options/keep-open') == 'always'     # (mpv_scripts/ytdlp_addresses.lua)
    # and with no subtitles of mpv's own, the window starting them once their tracks are read (SUBTITLES_START)
    assert (query(w, 'file-local-options/sid'), query(w, 'file-local-options/secondary-sid')) == (False, False)
    w.backend.command('seek', 7.5, 'absolute')
    wait_until(app, lambda: w.up_next_active(), 20)
    assert w.up_next_target.name == 'Entry 2' and w.plays_next()
    w.backend.set('pause', True)                # as mpv pauses at the end (keep-open), when its sound has ended
    wait_until(app, lambda: w.paused, 10)
    w.play_up_next()
    wait_until(app, lambda: playing(w, 'Entry 2'), 60)
    assert runs(record)[-1] == (f'http://127.0.0.1:{port}/watch?v=e2', fresh)
    wait_until(app, lambda: w.position > 0.5, 10)     # it plays, from its start
    assert query(w, 'pause') is False and not w.paused
    # A reload (another Quality, the sign-in) opens the entry again where it is, with its own choices (here a
    # German track asked for it), not the page from its first entry. (A Quality's height is not asked here: the
    # stand-in runs through cmd.exe, which reads its format's < as a redirection.)
    w.backend.command('seek', 2.0, 'absolute')
    wait_until(app, lambda: abs(w.position - 2.0) < 0.5, 10)
    w.audio_language = 'de'
    w.url.setText(w.source)
    w.open_source(resume=True, status='Changing resolution…')
    wait_until(app, lambda: len(runs(record)) == 4 and playing(w, 'Entry 2'), 60)
    again, reopened = runs(record)[-1]
    assert again == f'http://127.0.0.1:{port}/watch?v=e2' and 'bestaudio[language=de]' in reopened
    wait_until(app, lambda: w.position > 0, 10)
    assert 1.5 < w.position < 4.0 and page.playlist_label() == '2/2'      # its first time is where it was
    # The last entry's end: nothing counts down; Previous goes back
    w.backend.command('seek', 7.5, 'absolute')
    wait_until(app, lambda: w.display.at_end, 20)
    app.processEvents()
    assert not w.up_next_active() and not w.plays_next()
    w.play_neighbor(-1)
    wait_until(app, lambda: playing(w, 'Entry 1'), 60)
    assert runs(record)[4:] == [(f'http://localhost:{port}/watch?v=e1', fresh)]     # a new video: YouTube's track


def test_an_entry_that_fails_says_why_and_the_next_one_plays(window):
    w, address, record = window
    app = styled_app()
    page = page_playlist.page_playlist_of(w)
    port = address.rsplit(':', 1)[1]
    w.url.setText(f'http://127.0.0.1:{port}/watch?list=pf')
    w.open_source()
    wait_until(app, lambda: playing(w, 'Entry 2'), 60)
    assert w.error_banner.isHidden() and list(page.failures.values()) == ['The video is private.']
    assert 'Player: playlist entry not opened: The video is private.' in w.log_window.text()


def test_a_video_of_a_youtube_playlist_plays_on_through_it_on_the_keys(window, monkeypatch):
    """YouTube's address of a video in a playlist plays the video, then the playlist on from it: yt-dlp lists it
    (--yes-playlist; its entries are asked without), and mpv's hook starts at the video. Shift+P and Shift+N, the bar's
    buttons and the media keys (Windows' media controls a stand-in here) go through the playlist; a page's playlist
    opened next starts at its first video. YouTube's share link of the video in its playlist (youtu.be/…?list=…)
    plays the same; its time (t=) is the video's: its entry starts there. The video keeps its YouTube position each
    time its entry plays, and a renderer restart opens the playlist again at the video that played, at its time."""
    from PySide6.QtCore import Qt
    from luxacris import local_shell
    from luxacris.browser_bridge import BrowserBridge
    from luxacris.local_keys import parse
    from test_local_shell import FakeControls
    w, served, record = window
    app = styled_app()
    page = page_playlist.page_playlist_of(w)
    made = []
    monkeypatch.setattr(local_shell, 'SMTC_ENABLED', True)
    monkeypatch.setattr(local_shell, 'media_controls', lambda hwnd: made.append(FakeControls(hwnd)) or made[-1])
    w.browser_bridge = BrowserBridge(w, name=f'luxacris-unit-{os.getpid()}-{id(w)}')

    def press(key):
        code, modifiers = parse(key)
        w.key_action(code, Qt.KeyboardModifier(modifiers))()

    # (A space in the address: mpv quotes the argument for the stand-in, which runs through cmd.exe, where a bare &
    # would end the command; yt-dlp itself is no batch file.)
    w.url.setText('https://youtu.be/ytEntryTwo2?pp=a b&t=3&list=yt')
    w.open_source()
    wait_until(app, lambda: playing(w, 'Entry 2') and w.position > 0, 60)
    assert 2.5 <= w.position < 6        # from the address's time, not the entry's start
    listing, *entries = asked(record)
    assert '--yes-playlist' in listing and listing[-1] == 'https://www.youtube.com/watch?v=ytEntryTwo2&pp=a b&t=3&list=yt'
    resume = w.youtube_resume
    wait_until(app, lambda: resume.timer.isActive(), 20)     # its YouTube position, kept
    assert entries and not [args for args in entries if '--yes-playlist' in args]
    assert page.playlist_label() == '2/2' and [e.title for e in page.page_entries()] == ['Entry 1', 'Entry 2']
    press('Shift+P')
    wait_until(app, lambda: playing(w, 'Entry 1') and w.youtube_source() == 'ytEntryOne1', 60)
    app.processEvents()
    assert not resume.timer.isActive() and resume.video == 'ytEntryTwo2'
    assert w.next_button.isVisibleTo(w.controls) and w.next_button.toolTip() == 'Next: Entry 2 (Shift+N)'
    w.next_button.click()                       # the bar's Next
    wait_until(app, lambda: playing(w, 'Entry 2'), 60)
    wait_until(app, lambda: resume.timer.isActive(), 20)     # the video opened, again: kept again
    wait_until(app, lambda: made and ('set_buttons', True, False) in made[-1].calls, 10)
    made[-1].buttonPressed.emit('previous')     # the media key, or the flyout's Previous
    wait_until(app, lambda: playing(w, 'Entry 1'), 60)
    press('Shift+N')
    wait_until(app, lambda: playing(w, 'Entry 2'), 60)
    press('Shift+P')
    wait_until(app, lambda: playing(w, 'Entry 1'), 60)
    w.backend.command('seek', 4.0, 'absolute')
    wait_until(app, lambda: w.position >= 4.0, 10)
    w._restart_mpv(w.DRIVER_RESET, 'a test of the restart')
    wait_until(app, lambda: not w.restart_pending and playing(w, 'Entry 1') and w.position > 0, 90)
    assert 3.5 <= w.position < 8        # the video that played, at its time
    assert asked(record)[-2][-1] == 'https://www.youtube.com/watch?v=ytEntryOne1&pp=a b&list=yt'     # (no t=)
    w.url.setText(f'http://127.0.0.1:{served.rsplit(":", 1)[1]}/watch?list=pl')
    w.open_source()
    wait_until(app, lambda: w.loaded and not w.loading and page.playlist_label(), 60)
    assert page.playlist_label() == '1/2' and playing(w, 'Entry 1')


def test_the_tab_has_no_say_over_a_playlist_the_viewer_opens(window, monkeypatch):
    """A video handed over from a tab, then the tab's own address of it in a playlist opened in the window: the
    window's own open ends the hand-over, so the tab's release and controls reach nothing of the playlist, and it is
    told nothing of its ends."""
    from luxacris.browser_bridge import BrowserBridge
    from test_browser import FakeClient
    w, served, record = window
    app = styled_app()
    monkeypatch.setattr(w, 'show', lambda: None)
    bridge = w.browser_bridge = BrowserBridge(w, name=f'luxacris-unit-{os.getpid()}-{id(w)}')
    video = 'aqz-KE-bpKQ'
    play = bridge.handle({'action': 'open', 'url': f'https://youtu.be/{video}', 'history': 'auto'})['playId']
    wait_until(app, lambda: w.loaded and not w.loading, 60)
    tab = bridge.watcher = FakeClient(b'')
    w.url.setText(f'https://www.youtube.com/watch?v={video}&pp=a b&list=yt')       # (pp: as above)
    w.open_source()
    wait_until(app, lambda: playing(w, 'Entry 1'), 60)
    told = tab.written
    assert not bridge.handle({'action': 'status', 'watchPlay': play})['ok']        # the tab's session ends
    for command in ({'action': 'release', 'video': video}, {'action': 'pause', 'video': video, 'value': True}):
        with pytest.raises(ValueError):
            bridge.handle(command)
    assert not bridge.handle({'action': 'transport', 'video': video, 'playId': play, 'value': ['next']})['ok']
    w.backend.command('seek', 7.5, 'absolute')
    wait_until(app, lambda: w.up_next_active(), 20)
    assert not w._parked and w.up_next_target.name == 'Entry 2' and tab.written == told
    assert 'playId' not in bridge.state()


def track(w):
    return (youtube_audio.playing(w) or {}).get('key')


def test_each_entry_starts_on_youtubes_track_after_a_pick(dubbed):
    """A track picked in one video of the playlist is that video's: the next starts on the track YouTube marks as
    its default, as a video opened does (mpv would take the track number a pick left: the entries have mpv's
    aid=auto as their own, from the window's options for them)."""
    w, app = dubbed, styled_app()
    w.url.setText('https://www.youtube.com/playlist?list=pd')
    w.open_source()
    wait_until(app, lambda: playing(w, 'Dub 1') and w.audio_tracks and track(w), 60)
    assert track(w) == 'en' and w.youtube_source() == 'dubbedEntr1'
    assert w.select_audio_track('de')
    wait_until(app, lambda: track(w) == 'de', 20)
    w.play_neighbor(1)
    wait_until(app, lambda: playing(w, 'Dub 2') and w.audio_tracks and track(w), 60)
    assert track(w) == 'en' and w.youtube_source() == 'dubbedEntr2' and w.audio_language is None
