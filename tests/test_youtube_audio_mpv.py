# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The YouTube player's audio tracks against a real mpv and its ytdl hook. Run with LUXACRIS_INTEGRATION=1 on
Windows.

A stand-in for yt-dlp (tests/ytdlp_stub.py, through LUXACRIS_YT_DLP) answers for a video of two audio tracks
whose streams the test serves on 127.0.0.1 (nothing leaves the machine): the picture alone, and an English and a
German sound alone. The window stays off-screen and never takes focus (conftest); mpv runs with --ao=null, so
nothing is heard.
"""
import functools
import http.server
import subprocess
import sys
import threading
import wave
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings

from luxacris import youtube_audio
from luxacris.config import executable
from conftest import background_window, styled_app
from local_fixtures import write_y4m
from test_player import wait_until

pytestmark = pytest.mark.integration

STUB = Path(__file__).with_name('ytdlp_stub.py')
ADDRESS = 'https://www.youtube.com/watch?v=dubbedTrack'


def encode(source, destination, *options):
    result = subprocess.run([executable('mpv'), '--no-config', '--msg-level=all=error', str(source),
                             f'--o={destination}', *options],
                            capture_output=True, text=True, timeout=120, creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode or not Path(destination).is_file():
        raise RuntimeError(f'mpv could not encode {destination}: {result.stderr or result.stdout}')


@pytest.fixture(scope='module')
def served(tmp_path_factory):
    """(address, the paths asked for) of a local web server of video.mp4 (the picture alone), en.m4a and
    de.m4a (a sound alone each)."""
    folder = tmp_path_factory.mktemp('dub')
    write_y4m(folder / 'clip.y4m', seconds=6)
    encode(folder / 'clip.y4m', folder / 'video.mp4', '--ovc=libx264', '--ovcopts=preset=ultrafast,g=24')
    for code, level in (('en', 3000), ('de', 9000)):
        with wave.open(str(folder / f'{code}.wav'), 'wb') as sound:
            sound.setparams((2, 2, 48000, 0, 'NONE', ''))
            sound.writeframes(level.to_bytes(2, 'little', signed=True) * 2 * 48000 * 6)
        encode(folder / f'{code}.wav', folder / f'{code}.m4a', '--oac=aac', '--of=mp4')
    asked = []

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def do_GET(self):
            asked.append(self.path)
            super().do_GET()

        def log_message(self, *args):
            pass
    httpd = http.server.ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(Quiet, directory=str(folder)))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f'http://127.0.0.1:{httpd.server_port}', asked
    httpd.shutdown()


@pytest.fixture
def window(served, tmp_path, monkeypatch):
    """The YouTube window on a real mpv, its yt-dlp the stand-in: (window, its loadfile commands)."""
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
    loads = []
    command = w.backend.command

    def recorded(*args):
        if args[:1] == ('loadfile',):
            loads.append(args)
        return command(*args)
    monkeypatch.setattr(w.backend, 'command', recorded)
    try:
        wait_until(app, lambda: w.backend.connected, 30)
        yield w, loads
    finally:
        w.close()
        app.processEvents()


def playing(w):
    return (youtube_audio.playing(w) or {}).get('key')


def opened(w, address=ADDRESS, **open_):
    """Open `address` (open_source's own keywords) and wait until its tracks are read and one plays."""
    app = styled_app()
    w.url.setText(address)
    w.media_tracks = []         # a reopen keeps the last list until mpv's for this file comes
    w.open_source(**open_)
    wait_until(app, lambda: not w.loading and w.loaded and w.source == address and w.audio_tracks and playing(w), 60)
    return playing(w)


def test_a_video_starts_on_the_track_asked_and_a_pick_switches_it_with_no_reload(served, window):
    _, asked = served
    w, loads = window
    before = len(asked)
    assert opened(w, audio='de') == 'de'        # the page's German, at a handoff
    assert [(t['key'], t['name']) for t in w.audio_tracks] == [('en', 'English original'), ('de', 'German')]
    fetched = asked[before:]
    assert '/de.m4a' in fetched and '/en.m4a' not in fetched     # mpv opens the track it plays only
    start = w.position
    assert w.select_audio_track('en')
    wait_until(styled_app(), lambda: playing(w) == 'en' and '/en.m4a' in asked[before:], 20)
    wait_until(styled_app(), lambda: w.position > start + 0.5, 20)     # the picture goes on
    assert len(loads) == 1, loads                                     # no reload
    assert youtube_audio.rows(w, 'audio')[1]['value'] == 'English original'


def test_each_video_starts_on_the_track_asked_for_it_after_a_pick(window):
    """A pick sets the playing file's track; the next file, of the same tracks (mpv would take a track number left
    from before), starts on the one its format choice asks for."""
    w, _ = window
    assert opened(w, audio='de') == 'de'
    assert w.select_audio_track('en')
    wait_until(styled_app(), lambda: playing(w) == 'en', 20)
    assert opened(w, audio='de') == 'de', 'a new handoff of the page\'s German'
    assert w.select_audio_track('de')
    assert opened(w, 'https://www.youtube.com/watch?v=dubbedTrac2') == 'en', 'the next video: YouTube\'s default'
    assert w.select_audio_track('de')
    wait_until(styled_app(), lambda: playing(w) == 'de', 20)
    assert opened(w, 'https://www.youtube.com/watch?v=dubbedTrac2', resume=True) == 'de', 'a reload keeps the pick'


def ask(w, prop):
    """mpv's `prop` now (its reply to the window's query)."""
    replies = []
    w.query(prop, replies.append)
    wait_until(styled_app(), lambda: replies, 10)
    return replies[0]


def night_in_chain(w):
    return [(entry.get('label'), entry.get('enabled', True)) for entry in ask(w, 'af') or []]


def test_the_sound_choices_reach_mpv_and_its_answers_reach_the_rows(window):
    """Night mode's filter in mpv's chain while a video plays, read back by its row; Maximum volume and the audio
    delay as mpv holds them. mpv runs with --ao=null: nothing is heard, no device opens."""
    from luxacris import local_volume
    w, _ = window
    errors = []
    w.backend.command_error.connect(errors.append)
    assert opened(w, audio='en') == 'en'
    assert youtube_audio.change(w, {'night': 'strong'})
    wait_until(styled_app(), lambda: night_in_chain(w) == [('luxacris-night', True)], 10)
    assert w.sound.night_value() == 'Strong'
    assert ask(w, 'ad-lavc-ac3drc') == 2 and ask(w, 'audio-normalize-downmix') is True
    youtube_audio.change(w, {'night': 'off'})
    wait_until(styled_app(), lambda: night_in_chain(w) == [], 10)
    local_volume.feature_of(w).change({'volumeMax': 150})
    assert ask(w, 'volume-max') == 150
    wait_until(styled_app(), lambda: local_volume.feature_of(w).volume_max_value() == '150 %', 10)
    youtube_audio.change(w, {'delay': 50})
    assert ask(w, 'audio-delay') == pytest.approx(w.audio_delay()) and w.sound.device_delay() == 0.05
    assert not [e for e in errors if "'get_property'" not in e], errors      # the player's own questions aside


def test_a_night_filter_mpv_does_not_run_is_said_and_nothing_else_changes(window, monkeypatch):
    """A graph mpv cannot make (the model of a filter it refuses): mpv refuses it at the command and its chain stays
    as it was; the row and the picture say it in the player's words, no error banner; the sound goes on."""
    from luxacris import local_audio
    w, _ = window
    shown = []
    show_text = w.show_text
    monkeypatch.setattr(w, 'show_text', lambda text, *args: (shown.append(text), show_text(text, *args)))
    assert opened(w, audio='en') == 'en'
    monkeypatch.setitem(local_audio.NIGHT_GRAPHS, 'light', 'nosuchfilter=x=1')
    youtube_audio.change(w, {'night': 'light'})
    wait_until(styled_app(), lambda: w.sound.night_value() == 'Not used · not taken', 10)
    assert shown[-1] == 'The video renderer did not take the night filter, so the sound plays as it is.'
    assert w.error_banner.isHidden() and night_in_chain(w) == []
    start = w.position
    wait_until(styled_app(), lambda: w.position > start + 0.5, 20)     # it plays on
    assert ask(w, 'aid') is not False
