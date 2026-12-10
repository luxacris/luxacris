# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Open URL… in the local player (design 11.15) with a fake mpv: addresses, keys, drops, the
stream's state and what it leaves alone (history, neighbours)."""
import os
from pathlib import Path

import pytest
from PySide6.QtCore import QMimeData, QObject, QPointF, Qt, QUrl, Signal
from PySide6.QtGui import QDropEvent

from luxacris import local_shell
from luxacris.backend import MpvBackend
from luxacris.local_app import LocalPlayerWindow
from luxacris.local_media import stream_name, stream_url
from luxacris.local_view import ViewFeature
from luxacris.view_math import screenshot_path
from test_local_player import (AUDIO, load, loadfile, make_window, media,  # noqa: F401 (media and
                               no_display_probe, qapp)                     # no_display_probe: fixtures)
from test_local_view import screenshot_folder

K, M = Qt.Key, Qt.KeyboardModifier
HLS = 'https://test-streams.mux.dev/x36xhzz/x36xhzz.m3u8'


def loaded_stream(window, title=None, file_format='hls'):
    window._event({'event': 'start-file'})
    window._event({'event': 'property-change', 'name': 'file-format', 'data': file_format})
    window._event({'event': 'property-change', 'name': 'duration', 'data': 634.5})
    window._event({'event': 'file-loaded'})
    window._event({'event': 'property-change', 'name': 'track-list', 'data': AUDIO})
    if title:
        window._event({'event': 'property-change', 'name': 'media-title', 'data': title})


def test_stream_url_accepts_only_web_addresses():
    assert stream_url(f'  "{HLS}" ') == HLS
    # mpv's ytdl hook and its HLS demuxer recognise only a lower-case scheme.
    assert stream_url('HTTP://Example.com/v.mpd') == 'http://Example.com/v.mpd'
    assert stream_url('Https://example.com/A%20B.m3u8') == 'https://example.com/A%20B.m3u8'
    for text in ('', None, 'example.com/v.m3u8', 'file:///C:/v.mkv', r'C:\Films\v.mkv', 'http://', 'https:///x',
                 'ftp://example.com/v.mkv', 'https://exa mple.com/v', 'https://[::1/x'):
        assert stream_url(text) is None, text


def test_stream_name_is_a_safe_file_name():
    assert stream_name(HLS) == 'test-streams.mux.dev · x36xhzz'
    assert stream_name('https://example.com/') == 'example.com'
    assert stream_name('https://example.com/a%20b.mp4') == 'example.com · a b'
    assert stream_name(HLS, 'Big: "Buck" / Bunny?') == 'Big Buck Bunny'
    assert stream_name(HLS, HLS) == 'test-streams.mux.dev · x36xhzz'   # mpv's title is the address itself
    assert stream_name('https://example.com/', '...') == 'Stream'
    assert len(stream_name(HLS, 'x' * 300)) == 70
    assert screenshot_path(Path('C:/shots'), '', 62.5, name=stream_name(HLS)).name == \
        'test-streams.mux.dev · x36xhzz 0-01-02.500.jpg'


def test_open_url_plays_the_address_with_ytdl_for_pages(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch)
    monkeypatch.setattr(LocalPlayerWindow, 'ask_url', lambda self: f' {HLS} ')
    try:
        window.open_url()
        command = loadfile(fake)
        assert command[1] == HLS and command[2] == 'replace'
        options = command[4]
        # A page goes through yt-dlp: by default its format is the YouTube player's Auto, mpv's own
        # (the player's options for every page and playlist entry, local_ytdlp; design 11.30).
        assert '--ytdl-format=bestvideo+bestaudio/best' in window.mpv_arguments() and options['start'] == '0'
        assert window.stream_url == HLS and window.local_path == '' and window.opened == HLS
        assert window.windowTitle() == 'test-streams.mux.dev · x36xhzz · Lux Acris'
        assert window.stack.currentWidget() is window.video
        loaded_stream(window, title='Big Buck Bunny')
        # Not dropped as a late reply for a closed file (the guards follow the stream too).
        assert window.media_tracks and window.loaded
        assert window.windowTitle() == 'Big Buck Bunny · Lux Acris'
        assert window._streamed()            # Auto's stream rules (e.g. Sharpen) apply
        assert window.info_lines()[0] == 'Big Buck Bunny'
        window.video_params = {'w': 1920, 'h': 1080, 'gamma': 'bt.1886', 'primaries': 'bt.709', 'pixelformat': 'yuv420p'}
        assert any(line.startswith('Input: HLS · ') for line in window.info_lines())
        # No neighbours, no Up next and no history for a stream.
        assert not window.next_button.isEnabled() and not window.previous_button.isEnabled()
        window._event({'event': 'property-change', 'name': 'eof-reached', 'data': True})
        assert not window.up_next_active()
        window.close_file()
        assert window.stream_url == '' and window.windowTitle() == 'Lux Acris'
        assert not window.library.has_entries()
    finally:
        window.close()


def test_ctrl_l_and_both_menus_open_url(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMenu
    window, fake = make_window(tmp_path, monkeypatch)
    asked = []
    monkeypatch.setattr(LocalPlayerWindow, 'ask_url', lambda self: asked.append(1))
    try:
        window.key_action(K.Key_L, M.ControlModifier)()
        assert asked == [1] and loadfile(fake) is None      # cancelled: nothing opens
        window.show_source()                                  # the base window's Ctrl+L hook
        assert asked == [1, 1]
        menu = QMenu(window)
        window.context_actions(menu)
        entry = next(a for a in menu.actions() if a.text().startswith('Open URL…'))
        assert entry.text() == 'Open URL…\tCtrl+L'
        entry.trigger()
        assert asked == [1, 1, 1]
        menu.deleteLater()
        assert window.key_text('open_file') == 'Ctrl+O' and window.key_text('open_url') == 'Ctrl+L'
    finally:
        window.close()


def test_home_page_menu_has_open_url(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch)
    asked = []
    monkeypatch.setattr(LocalPlayerWindow, 'ask_url', lambda self: asked.append(1))
    try:
        menu = window.home.context_menu()
        entry = next(a for a in menu.actions() if a.text() == 'Open URL…\tCtrl+L')   # the key in effect
        entry.trigger()
        assert asked == [1]
        menu.deleteLater()
    finally:
        window.close()


def test_a_bad_address_says_why(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        assert window.open_stream('example.com/video.m3u8') is False
        assert loadfile(fake) is None and not window.error_banner.isHidden()
        assert 'http or https' in window.error_banner.text()
    finally:
        window.close()


def test_a_dropped_link_plays(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        for build in (lambda mime: mime.setUrls([QUrl(HLS)]), lambda mime: mime.setText(HLS)):
            fake.clear()
            mime = QMimeData()
            build(mime)
            event = QDropEvent(QPointF(10, 10), Qt.DropAction.CopyAction, mime, Qt.MouseButton.NoButton,
                               Qt.KeyboardModifier.NoModifier)
            window.dropEvent(event)
            assert event.isAccepted() and loadfile(fake)[1] == HLS
    finally:
        window.close()


def test_a_dropped_link_keeps_its_escapes(tmp_path, monkeypatch):
    # QUrl.toString() decodes %20 to a space, which stream_url rightly refuses.
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        for url, expected in ((QUrl('https://example.com/my%20video/clip.m3u8'),
                               'https://example.com/my%20video/clip.m3u8'),
                              (QUrl('https://example.com/été/vidéo 1.mpd'),
                               'https://example.com/%C3%A9t%C3%A9/vid%C3%A9o%201.mpd')):
            fake.clear()
            mime = QMimeData()
            mime.setUrls([url])
            event = QDropEvent(QPointF(10, 10), Qt.DropAction.CopyAction, mime, Qt.MouseButton.NoButton,
                               Qt.KeyboardModifier.NoModifier)
            window.dropEvent(event)
            assert event.isAccepted() and loadfile(fake)[1] == expected
    finally:
        window.close()


class FakeControls(QObject):
    buttonPressed = Signal(str)

    def __init__(self, hwnd):
        super().__init__()
        self.calls = []

    def __getattr__(self, name):
        if name.startswith('set_') or name == 'close':
            return lambda *args: self.calls.append((name, *args))
        raise AttributeError(name)


def test_the_media_session_names_a_stream(tmp_path, monkeypatch):
    made = []
    monkeypatch.setattr(local_shell, 'SMTC_ENABLED', True)
    monkeypatch.setattr(local_shell, 'media_controls', lambda hwnd: made.append(FakeControls(hwnd)) or made[-1])
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.open_stream(HLS)
        loaded_stream(window)
        (controls,) = made
        assert ('set_title', 'test-streams.mux.dev · x36xhzz', '') in controls.calls
        controls.calls.clear()
        # A page's title arrives after file-loaded: the session follows it, with the host.
        window._event({'event': 'property-change', 'name': 'media-title', 'data': 'Big Buck Bunny'})
        assert controls.calls == [('set_title', 'Big Buck Bunny', 'test-streams.mux.dev')]
    finally:
        window.close()


def test_a_file_after_a_stream_is_a_file_again(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.open_stream(HLS)
        loaded_stream(window)
        load(window, fake, files['Ep 1.mkv'])
        assert window.stream_url == '' and window.local_path == str(files['Ep 1.mkv'].resolve())
        assert 'ytdl-format' not in loadfile(fake)[4]
        assert window.windowTitle() == 'Ep 1.mkv · Lux Acris'
        window.open_stream(HLS)
        assert window.local_path == '' and window.stream_url == HLS
        loaded_stream(window)
        window.close_file()
        # A stream never enters the history.
        assert not any(stream_url(e.path) for e in window.library.recent(12))
    finally:
        window.close()


def test_open_url_while_mpv_starts_opens_once_ready(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch, connect=False)
    try:
        assert window.open_stream(HLS) is True and loadfile(fake) is None
        monkeypatch.setattr(MpvBackend, 'connected', property(lambda self: True))
        window._ready()
        assert loadfile(fake)[1] == HLS and window.stream_url == HLS
    finally:
        window.close()


def test_a_failed_stream_returns_home(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.open_stream(HLS)
        window._event({'event': 'end-file', 'reason': 'error', 'file_error': 'loading failed'})
        assert window.stream_url == '' and window.stack.currentWidget() is window.home
    finally:
        window.close()


def test_a_stream_with_nothing_to_decode_says_why(tmp_path, monkeypatch):
    # player.vimeo.com's encrypted HLS: yt-dlp did not flag it, mpv loaded it with no tracks.
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.open_stream(HLS)
        loaded_stream(window)
        fake.reply(window, 'track-list', AUDIO)          # playable: nothing happens
        assert window.stream_url == HLS and window.error_banner.isHidden()
        window.open_stream(HLS)
        loaded_stream(window)
        fake.reply(window, 'track-list', [{'id': 1, 'type': 'sub'}])
        assert window.stream_url == '' and window.stack.currentWidget() is window.home
        assert not window.error_banner.isHidden() and 'DRM' in window.error_banner.text()
        # Audio alone (a radio stream) or video alone plays.
        for tracks in ([{'id': 1, 'type': 'audio'}], [{'id': 1, 'type': 'video'}, {'id': 1, 'type': 'sub'}]):
            window.open_stream(HLS)
            loaded_stream(window)
            fake.reply(window, 'track-list', tracks)
            assert window.stream_url == HLS and window.stack.currentWidget() is window.video, tracks
        # A reply for a stream already closed or replaced changes nothing.
        window.open_stream(HLS)
        loaded_stream(window)
        window.open_stream(HLS + '?b')
        fake.reply(window, 'track-list', [])
        assert window.stream_url == HLS + '?b'
    finally:
        window.close()


def test_screenshot_of_a_stream_is_named_after_it(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        view = next(f for f in window.features if isinstance(f, ViewFeature))
        view.set_screenshot_options(folder=str(screenshot_folder(tmp_path, monkeypatch)))
        monkeypatch.setattr(window.backend, 'command_async', lambda *args: fake.command(*args))
        monkeypatch.setattr(window.backend, 'set', lambda *args: None)
        window.open_stream(HLS)
        loaded_stream(window, title='Big Buck Bunny')
        window.position = 62.5
        path = view.screenshot()
        assert path is not None and path.name == 'Big Buck Bunny 0-01-02.500.jpg'
        assert fake.calls[-1] == ('screenshot', 'scaled+subtitles')
    finally:
        window.close()


def test_backend_runs_ytdl_without_web_metadata(monkeypatch):
    from luxacris import backend as backend_module
    qapp()
    monkeypatch.setattr(backend_module, 'executable', lambda name: f'{name}.exe')
    monkeypatch.setattr(backend_module, 'renderer_arguments', lambda *a, **k: ['--vo=gpu-next'])
    for web, ytdl, expected in ((True, None, True), (False, None, False), (False, True, True)):
        backend = MpvBackend()
        started = []
        monkeypatch.setattr(backend.process, 'start', lambda program, args: started.append(args))
        monkeypatch.setattr(backend.retry, 'start', lambda *a: None)
        backend.start(1, web=web, ytdl=ytdl)
        args = started[0]
        assert ('--ytdl=yes' in args) is expected and ('--ytdl=no' in args) is not expected
        assert any(a.startswith('--script-opts-append=ytdl_hook-ytdl_path=') for a in args) is expected
        assert backend.web is web
        # A restart starts the same mpv again.
        assert backend._start_args[2:] == (web, (), expected if ytdl is None else ytdl, None)
    # The local player names its yt-dlp itself (local_ytdlp.hook_path): always a path, never a search.
    backend = MpvBackend()
    started = []
    monkeypatch.setattr(backend.process, 'start', lambda program, args: started.append(args))
    monkeypatch.setattr(backend.retry, 'start', lambda *a: None)
    backend.start(1, web=False, ytdl=True, ytdl_path=r'C:\own\yt-dlp.exe')
    assert r'--script-opts-append=ytdl_hook-ytdl_path=C:\own\yt-dlp.exe' in started[0]
    assert backend._start_args[-1] == r'C:\own\yt-dlp.exe'


def test_mpvs_path_gets_no_deno_folder_in_an_installed_build(monkeypatch, tmp_path):
    """Not the current folder, not a leftover .tools\\deno: the PATH mpv inherits is the user's."""
    from luxacris import backend as backend_module, ytdlp
    qapp()
    monkeypatch.setattr(backend_module, 'executable', lambda name: f'{name}.exe')
    monkeypatch.setattr(backend_module, 'renderer_arguments', lambda *a, **k: ['--vo=gpu-next'])
    (tmp_path / 'deno.exe').write_bytes(b'x')
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv('LUXACRIS_DENO', raising=False)
    tools = tmp_path / 'root' / '.tools' / 'deno'
    tools.mkdir(parents=True)
    (tools / 'deno.exe').write_bytes(b'x')
    monkeypatch.setattr(ytdlp, 'ROOT', tmp_path / 'root')
    for frozen, first in ((True, None), (False, str(tools))):
        monkeypatch.setattr(ytdlp, 'installed', lambda: frozen)
        backend = MpvBackend()
        monkeypatch.setattr(backend.process, 'start', lambda program, args: None)
        monkeypatch.setattr(backend.retry, 'start', lambda *a: None)
        backend.opened_deno, backend.runtime_names = r'C:\old\deno.exe', True     # a page's, before a restart
        backend.opened_copy = ytdlp.Copy('own', r'C:\old\yt-dlp.exe', 'own')
        backend.start(1, ytdl=True, ytdl_path=r'C:\own\yt-dlp.exe')
        assert backend.opened_deno is None and backend.runtime_names is None            # a new mpv: no page yet
        assert backend.opened_copy is None
        path = backend.process.processEnvironment().value('PATH')
        inherited = backend_module.QProcessEnvironment.systemEnvironment().value('PATH')
        assert path == (inherited if first is None else first + os.pathsep + inherited)
        assert backend.ytdl_path == r'C:\own\yt-dlp.exe'
        assert backend.deno_path == ('' if first is None else str(tools / 'deno.exe'))   # what failure() compares
