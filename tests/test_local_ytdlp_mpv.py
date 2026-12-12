# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Addresses and yt-dlp against a real mpv (design 11.30). Run with LUXACRIS_INTEGRATION=1 on Windows.

A stub stands in for yt-dlp (a .cmd running tests/ytdlp_stub.py with this Python, given through
LUXACRIS_YT_DLP: the player's own copy of a test; Your own copy takes only a full path to an .exe): it
records the arguments mpv's hook gives it and answers as yt-dlp would, with the JSON of a clip served on
127.0.0.1 or with one of yt-dlp's error messages. Nothing leaves the machine, no real yt-dlp or
site is involved, and no browser cookies are read. Windows stay off-screen and never take focus
(conftest); mpv runs with --ao=null.
"""
import json
from pathlib import Path
import sys
import time

import pytest
from PySide6.QtCore import QSettings

from luxacris import local_ytdlp, ytdlp
from conftest import styled_app
from test_local_integration import Player
from test_local_streams_mpv import encode, served, stream_loaded  # noqa: F401 (served: a fixture)
from local_fixtures import write_y4m  # noqa: F401

pytestmark = pytest.mark.integration
STUB = Path(__file__).with_name('ytdlp_stub.py')


@pytest.fixture
def app():
    return styled_app()


def stub(folder, name, clip_url):
    """A yt-dlp stand-in at ``folder``/``name``.cmd; its runs are recorded in ``folder``/``name``.jsonl."""
    folder.mkdir(parents=True, exist_ok=True)
    record = folder / f'{name}.jsonl'
    path = folder / f'{name}.cmd'
    path.write_text(f'@"{sys.executable}" -I "{STUB}" "{record}" "{clip_url}" %*\r\n', encoding='ascii')
    return path, record


def runs(record):
    return [json.loads(line) for line in record.read_text(encoding='utf-8').splitlines()] if record.is_file() else []


def player_with(app, tmp_path, **settings):
    values = QSettings(str(tmp_path / 'local.ini'), QSettings.Format.IniFormat)
    for key, value in settings.items():
        values.setValue(f'ytdlp/{key}', value)
    values.sync()
    return Player(app, tmp_path)


def failed(player, timeout=30):
    window = player.window
    player.wait(lambda: not window.error_banner.isHidden() and 'Could not open the address' in
                window.error_banner.label.text(), timeout)
    return window.error_banner.label.text()


def clip(served):
    address, folder = served
    if not (folder / 'clip.mp4').is_file():
        encode(folder / 'clip.y4m', folder / 'clip.mp4')
    return f'{address}/clip.mp4'


def test_the_chosen_copy_runs_with_the_players_options_and_a_new_choice_reaches_the_hook(app, served, tmp_path,
                                                                                         monkeypatch):
    address, _ = served
    first, first_runs = stub(tmp_path / 'stubs', 'first', clip(served))
    second, second_runs = stub(tmp_path / 'stubs', 'second', clip(served))
    monkeypatch.setenv('LUXACRIS_YT_DLP', str(first))
    player = player_with(app, tmp_path)
    window = player.window
    try:
        assert window.open_stream(f'{address}/watch?v=ok')
        stream_loaded(player, timeout=60)
        assert player.query('user-data/mpv/ytdl/path') == str(first)
        (args,) = runs(first_runs)
        # The player's options (no config, no plugins, no update), Best's format, then the address.
        for option in ('--ignore-config', '--no-plugin-dirs', '--no-update', '--no-warnings', '-J'):
            assert option in args, args
        assert args[args.index('--format') + 1] == 'bestvideo+bestaudio/best'
        assert args[-2:] == ['--', f'{address}/watch?v=ok']
        assert 'Player: address: yt-dlp 2026.08.19 · LUXACRIS_YT_DLP · config and plugins off' in window.log_window.text()
        window.close_file()
        # Another copy while mpv runs: the next page runs it (change-list on script-opts).
        monkeypatch.setenv('LUXACRIS_YT_DLP', str(second))
        local_ytdlp.feature_of(window).set_source('auto')
        assert window.open_stream(f'{address}/watch?v=ok')
        stream_loaded(player, timeout=60)
        assert player.query('user-data/mpv/ytdl/path') == str(second) and len(runs(second_runs)) == 1
        assert len(runs(first_runs)) == 1
    finally:
        player.close()


def test_yt_dlps_error_becomes_a_short_reason_in_the_banner_and_the_log(app, served, tmp_path, monkeypatch):
    address, _ = served
    path, record = stub(tmp_path / 'stubs', 'private', f'{address}/clip.mp4')
    monkeypatch.setenv('LUXACRIS_YT_DLP', str(path))
    player = player_with(app, tmp_path, user_config=True)
    window = player.window
    try:
        assert window.open_stream(f'{address}/watch?v=private')
        assert failed(player) == 'Error: Could not open the address: The video is private.'
        assert 'Could not open the address: The video is private.' in window.log_window.text()
        (args,) = runs(record)
        # The user's own config and plugins, by their choice: the player leaves them on.
        assert '--ignore-config' not in args and '--no-plugin-dirs' not in args and '--no-update' in args
    finally:
        player.close()


def test_a_copy_that_is_not_there_is_never_replaced_by_another(app, served, tmp_path):
    address, _ = served
    gone = tmp_path / 'gone' / 'yt-dlp.exe'
    ytdlp.choose('own', str(gone))      # the copy both players run
    player = player_with(app, tmp_path)
    window = player.window
    try:
        assert window.open_stream(f'{address}/watch?v=ok')
        assert failed(player) == (f'Error: Could not open the address: yt-dlp is not installed: {gone} is not there, '
                                  'so pages cannot open. Download it or choose another copy: Video ▸ Addresses ▸ yt-dlp.')
        # mpv's hook tried the path it was given and found nothing else (not PATH's, not the player's own).
        assert player.query('script-opts')['ytdl_hook-ytdl_path'] == ytdlp.NO_COPY
        assert player.query('user-data/mpv/ytdl/path') == ''
    finally:
        player.close()


def option(args, name):
    """The value after ``name`` in a yt-dlp command line (None: not there)."""
    return args[args.index(name) + 1] if name in args else None


def test_a_pages_playlist_entries_run_with_the_players_options_and_sign_in_by_their_own_host(
        app, served, tmp_path, monkeypatch):
    from luxacris.config import format_selector
    address, _ = served
    port = address.rsplit(':', 1)[1]
    path, record = stub(tmp_path / 'stubs', 'playlist', clip(served))
    monkeypatch.setenv('LUXACRIS_YT_DLP', str(path))
    # Quality stays Best here: a .cmd stub cannot take the < of another quality's format (cmd.exe
    # reads it as a redirection); test_local_ytdlp checks each quality's format.
    player = player_with(app, tmp_path, extra='--geo-bypass', signin=True, browser='firefox')
    window = player.window
    try:
        # localhost is listed (the Sites box takes only names with a dot; the rule is the same). The stub
        # never reads a browser: --cookies-from-browser is only recorded.
        monkeypatch.setattr(local_ytdlp, 'check_sites', lambda text: ['localhost'])
        page = f'http://localhost:{port}/watch?list=pl'
        assert window.open_stream(page)
        # mpv opens the entries itself; the window does not play a page's playlist yet (the
        # entries' events are not its loadfile's), so the stub's runs are what is checked.
        player.wait(lambda: len(runs(record)) >= 2, 60)
        # The next entry only once mpv has loaded the first (its stub's run is recorded when it starts).
        deadline = time.monotonic() + 60
        while not (str(player.query('path') or '').endswith('/watch?v=e1') and player.query('duration')):
            assert time.monotonic() < deadline, runs(record)
        player.window.backend.command('playlist-next', 'force')
        player.wait(lambda: len(runs(record)) >= 3, 60)
        listing, first, second = runs(record)[:3]
        assert listing[-1] == page and first[-1].endswith('/watch?v=e1') and second[-1].endswith('/watch?v=e2')
        for args in (listing, first, second):
            # Every run has the player's options, Quality's format and the extra arguments.
            for name in ('--ignore-config', '--no-plugin-dirs', '--no-update', '--geo-bypass'):
                assert name in args, args
            assert option(args, '--format') == format_selector(0), args
        # Browser sign-in by each address's own host: the page and the localhost entry, not 127.0.0.1's.
        assert option(listing, '--cookies-from-browser') == 'firefox'
        assert option(first, '--cookies-from-browser') == 'firefox'
        assert '--cookies-from-browser' not in second
        text = window.log_window.text()
        assert 'Player: playlist entry: yt-dlp 2026.08.19 · LUXACRIS_YT_DLP' in text
        assert 'Browser sign-in: Firefox for localhost' in text
    finally:
        player.close()


def test_a_playlist_entry_reopened_for_another_quality_starts_where_it_was(app, served, tmp_path, monkeypatch):
    """The script's one-shot resume (local_ytdlp's _reopen for an entry mpv opened itself): mpv opens the
    entry again with playlist-play-index current, and the script starts it at that place, once. Quality
    itself stays Best (a .cmd stub cannot take another quality's format: see above)."""
    address, _ = served
    port = address.rsplit(':', 1)[1]
    path, record = stub(tmp_path / 'stubs', 'resume', clip(served))
    monkeypatch.setenv('LUXACRIS_YT_DLP', str(path))
    player = player_with(app, tmp_path)
    window = player.window
    try:
        assert window.open_stream(f'http://localhost:{port}/watch?list=pl')
        deadline = time.monotonic() + 60
        while not (str(player.query('path') or '').endswith('/watch?v=e1') and player.query('duration')):
            assert time.monotonic() < deadline, runs(record)
        window.backend.command('set_property', 'pause', True)
        pos = player.query('playlist-playing-pos')
        entry = player.query(f'playlist/{pos}/id')
        local_ytdlp.feature_of(window)._send_resume(entry, 3.0)
        count = len(runs(record))
        window.backend.command('playlist-play-index', 'current')
        player.wait(lambda: len(runs(record)) > count, 60)
        deadline = time.monotonic() + 60
        while not (str(player.query('path') or '').endswith('/watch?v=e1') and player.query('duration')):
            assert time.monotonic() < deadline, runs(record)
        # the entry's own start (the test server cannot seek, so its place is the option, not time-pos)
        assert str(player.query('file-local-options/start')).lstrip('+').startswith('3'), player.query(
            'file-local-options/start')
        assert player.query('user-data/luxacris/ytdlp-resume') is None      # once: the script deleted it
        assert player.query('playlist-playing-pos') == pos
        # a resume for another entry gives this one no start, and is deleted all the same
        local_ytdlp.feature_of(window)._send_resume(entry + 100, 4.0)
        count = len(runs(record))
        window.backend.command('playlist-play-index', 'current')
        player.wait(lambda: len(runs(record)) > count, 60)
        deadline = time.monotonic() + 60
        while not (str(player.query('path') or '').endswith('/watch?v=e1') and player.query('duration')):
            assert time.monotonic() < deadline, runs(record)
        assert not str(player.query('file-local-options/start') or '').lstrip('+').startswith('4')
        assert player.query('user-data/luxacris/ytdlp-resume') is None
    finally:
        player.close()


def test_an_entry_mpv_opens_after_a_failed_one_runs_with_the_sign_in_of_its_start(app, served, tmp_path, monkeypatch):
    """The local player answers each entry of a page's playlist as it starts (its script waits): Browser sign-in
    turned off in the YouTube player (the store both read) while the first entry opened, the entry mpv opens after
    that one failed runs without it. The stub never reads a browser: --cookies-from-browser is only recorded."""
    address, _ = served
    port = address.rsplit(':', 1)[1]
    path, record = stub(tmp_path / 'stubs', 'failed', clip(served))
    monkeypatch.setenv('LUXACRIS_YT_DLP', str(path))
    # localhost and 127.0.0.1 are listed (the Sites box takes only names with a dot; the rule is the same)
    monkeypatch.setattr(local_ytdlp, 'check_sites', lambda text: ['localhost', '127.0.0.1'])
    player = player_with(app, tmp_path, signin=True, browser='firefox', sites='localhost')
    window = player.window
    decide = local_ytdlp.AddressesFeature.entry_options

    def first_then_off(feature, url):
        given = decide(feature, url)
        window.settings.setValue('ytdlp/signin', False)        # the YouTube player's Off, as this entry opens
        return given
    monkeypatch.setattr(local_ytdlp.AddressesFeature, 'entry_options', first_then_off)
    try:
        assert window.open_stream(f'http://localhost:{port}/watch?list=pf')
        player.wait(lambda: len([args for args in runs(record) if '--version' not in args]) >= 3, 60)
        listing, failed, second = [args for args in runs(record) if '--version' not in args][:3]
        assert [args[-1].rsplit('/', 1)[1] for args in (listing, failed, second)] == [
            'watch?list=pf', 'watch?v=private', 'watch?v=e2']
        assert [option(args, '--cookies-from-browser') for args in (listing, failed, second)] == [
            'firefox', 'firefox', None]
    finally:
        player.close()
