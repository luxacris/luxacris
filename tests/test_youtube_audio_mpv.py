# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The YouTube player's audio tracks against a real mpv and its ytdl hook. Run with LUXACRIS_INTEGRATION=1 on
Windows.

A stand-in for yt-dlp (tests/ytdlp_stub.py, through LUXACRIS_YT_DLP) answers for a video of two audio tracks
whose streams the test serves on 127.0.0.1 (nothing leaves the machine): the picture alone, and an English and a
German sound alone. The window stays off-screen and never takes focus (conftest); mpv runs with --ao=null, so
nothing is heard (the test of an output that does not open: an endpoint WASAPI refuses, then mpv's null output, muted,
playing silence: no device opens).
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
    assert w.sound.night.value() == 'Strong'
    assert ask(w, 'ad-lavc-ac3drc') == 2 and ask(w, 'audio-normalize-downmix') is True
    youtube_audio.change(w, {'night': 'off'})
    wait_until(styled_app(), lambda: night_in_chain(w) == [], 10)
    local_volume.feature_of(w).change({'volumeMax': 150})
    assert ask(w, 'volume-max') == 150
    wait_until(styled_app(), lambda: local_volume.feature_of(w).volume_max_value() == '150 %', 10)
    youtube_audio.change(w, {'delay': 50})
    assert ask(w, 'audio-delay') == pytest.approx(w.audio_delay()) and w.sound.device_delay() == 0.05
    # A device the Local Player chose while this video plays (one that would not open): a delay key moves the delay
    # of the device mpv plays on and leaves the device as it is
    from PySide6.QtCore import Qt
    w.settings.setValue('audio/device', UNOPENED)
    w.key_action(Qt.Key.Key_Equal, Qt.KeyboardModifier.ControlModifier)()
    assert ask(w, 'audio-delay') == pytest.approx(w.audio_delay()) and w.sound.device_delay() == 0.06
    assert ask(w, 'audio-device') == 'auto'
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
    wait_until(styled_app(), lambda: w.sound.night.value() == 'Not used · not taken', 10)
    assert shown[-1] == 'The video renderer did not take the night filter, so the sound plays as it is.'
    assert w.error_banner.isHidden() and night_in_chain(w) == []
    start = w.position
    wait_until(styled_app(), lambda: w.position > start + 0.5, 20)     # it plays on
    assert ask(w, 'aid') is not False



# An endpoint no machine has: WASAPI refuses it, and mpv does not fall back (--audio-fallback-to-null=no)
UNOPENED = 'wasapi/{00000000-0000-0000-0000-000000000000}'
WORKING = 'null/test'           # mpv's null output: it opens, and nothing reaches a device


@pytest.mark.parametrize('local', [False, True], ids=['youtube', 'local'])
def test_a_working_output_picked_after_one_that_did_not_open_plays_the_track_there(tmp_path, monkeypatch, local):
    """mpv drops the track whose output does not open, and a reload of no output does nothing: a device pick, of the
    same device again too, selects the viewer's track again (local_audio.reopen, both players), and the track plays on
    one that opens; meanwhile the status says no output plays. No device opens: the first output is an endpoint WASAPI
    refuses, the second mpv's null output (taken as a device the player offers); muted, at volume 0, playing
    silence."""
    from luxacris import local_audio
    from luxacris.app import PlayerWindow
    from luxacris.local_app import LocalPlayerWindow
    app = styled_app()
    offered = local_audio.is_wasapi_device
    monkeypatch.setattr(local_audio, 'is_wasapi_device', lambda name: name == WORKING or offered(name))
    player = LocalPlayerWindow if local else PlayerWindow
    arguments = player.mpv_arguments
    # Without --ao=null (the null output is the device picked): the device names the output, mpv opens no other
    monkeypatch.setattr(player, 'mpv_arguments', lambda self: [
        *(a for a in arguments(self) if a != '--ao=null'), '--audio-fallback-to-null=no', '--mute=yes', '--volume=0'])
    settings = QSettings(str(tmp_path / 'player.ini'), QSettings.Format.IniFormat)
    settings.setValue('rescale', False)
    settings.setValue('audio/device', UNOPENED)
    w = player(settings=settings)
    background_window(w)
    try:
        wait_until(app, lambda: w.backend.connected, 30)
        assert ask(w, 'audio-device') == UNOPENED and ask(w, 'ao') in ([], None, '')
        video, sound = tmp_path / 'clip.y4m', tmp_path / 'silence.wav'
        write_y4m(video, seconds=20)
        with wave.open(str(sound), 'wb') as out:
            out.setparams((2, 2, 48000, 0, 'NONE', ''))
            out.writeframes(bytes(4 * 48000 * 20))
        if local:
            w.open_path(video)
        else:
            w.backend.command('loadfile', str(video), 'replace')
        wait_until(app, lambda: w.loaded, 20)
        w.backend.command('audio-add', str(sound), 'select')
        wait_until(app, lambda: any(t['type'] == 'audio' for t in ask(w, 'track-list') or [])
                   and ask(w, 'aid') is False and ask(w, 'current-ao') is None and w.position > 0.5, 15)
        track = next(t['id'] for t in ask(w, 'track-list') if t['type'] == 'audio')
        if local:
            wait_until(app, lambda: w.audio_status()[0] == 'No output', 15)
            pick = lambda device: w.set_audio_setup(device=device)     # noqa: E731 (its Output device page's)
        else:
            wait_until(app, lambda: 'Now: No audio output (see the Playback log)' in
                       [r.get('text') for r in youtube_audio.rows(w, 'audio')], 10)
            assert youtube_audio.main_row(w)[1] == 'No output'
            monkeypatch.setattr(w.sound, 'choices', lambda: [('auto', 'System default'), (WORKING, 'Test output'),
                                                             (UNOPENED, 'Saved device (unavailable)')])
            pick = lambda device: youtube_audio.change(w, {'device': device})  # noqa: E731
        sent, command = [], w.backend.command
        monkeypatch.setattr(w.backend, 'command', lambda *args: (sent.append(args), command(*args))[1])
        pick(UNOPENED)                                      # the same device again: its track asked for again
        assert ('set_property', 'aid', track) in sent
        wait_until(app, lambda: ask(w, 'aid') is False and ask(w, 'current-ao') is None, 15)
        pick(WORKING)
        wait_until(app, lambda: ask(w, 'aid') == track and ask(w, 'current-ao') == 'null', 15)
        start = w.position
        wait_until(app, lambda: w.position > start + 1, 15)     # it plays on, there
        if local:
            wait_until(app, lambda: w.audio_status()[0] == 'PCM 2.0', 15)
        else:
            wait_until(app, lambda: youtube_audio.rows(w, 'audio')[0]['text'].startswith('Now: PCM 2.0'), 10)
        assert ask(w, 'audio-device') == WORKING and settings.value('audio/device') == WORKING
    finally:
        w.close()
        app.processEvents()
