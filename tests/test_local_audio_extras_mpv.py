# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""WP-B against a real mpv (LUXACRIS_INTEGRATION=1): release on pause, night mode,
keep-awake and the per-file delay.

mpv runs with --ao=null (conftest), so no audio device is opened, exclusive
mode included; null AO accepts spdif formats, so bitstreaming is exercised
too. Whether a real receiver stays locked by the streamed silence can only be
checked by ear (design 9.2 WP-B, manual check).
"""
import pytest
from PySide6.QtCore import QSettings, Qt

from luxacris.local_audio import RELEASED, night_filter
from luxacris.local_audio_extras import AudioExtrasFeature
from test_local_integration import Player, app, media  # noqa: F401
from test_youtube_playlist_mpv import server  # noqa: F401

pytestmark = pytest.mark.integration

K, M = Qt.Key, Qt.KeyboardModifier


def out_format(window):
    return (window.audio_state.get('audio-out-params') or {}).get('format') or ''


def test_release_on_pause_closes_the_output_and_play_brings_it_back(app, media, tmp_path, monkeypatch):
    monkeypatch.setattr(AudioExtrasFeature, 'RELEASE_UNIT_MS', 10)  # "after 30 s" → 0.3 s
    player = Player(app, tmp_path, media['movie'])
    window = player.window
    feature = window.audio_extras
    try:
        player.loaded()
        window.set_audio_setup(exclusive=True)
        feature.set_receiver(release_after=30)
        player.wait(lambda: out_format(window))
        window.toggle_pause()
        player.wait(lambda: window.paused)
        player.wait(lambda: feature.released)
        # VERIFY: after `aid no` mpv closes the output; current-ao is unavailable.
        player.wait(lambda: player.query('current-ao') is None)
        assert player.query('file-local-options/aid') is False
        assert player.query('options/aid') is False  # restored by mpv when the file ends
        assert window.audio_status() == RELEASED
        window.toggle_pause()
        assert window.paused and feature.restoring
        player.wait(lambda: not window.paused)
        assert player.query('current-ao') == 'null' and player.query('audio-params')
        assert player.query('aid') == 1 and not feature.released

        # Released, then the next file: it opens with sound (no inherited aid=no), on the track its viewing
        # history kept (here the same file, closed on track 1), else on mpv's choice.
        window.toggle_pause()
        player.wait(lambda: feature.released)
        window.open_path(media['movie'], start=0)
        player.loaded(media['movie'])
        player.wait(lambda: player.query('current-ao') == 'null')
        entry = window.library.entry(media['movie'])
        assert entry is not None and entry.aid == 1
        assert player.query('options/aid') == entry.aid and isinstance(player.query('aid'), int)

        # Released, then the file is closed: the home page, nothing left pending.
        window.toggle_pause()
        player.wait(lambda: feature.released)
        window.toggle_pause()
        window.close_file()
        assert window.home_visible() and not feature.restoring and not feature.released
        assert not player.errors, player.errors
    finally:
        player.close()


def test_night_mode_filters_pcm_and_steps_aside_for_a_bitstream(app, media, tmp_path):
    player = Player(app, tmp_path, media['movie'])
    window = player.window
    feature = window.audio_extras
    night = lambda: [f.get('label') for f in player.query('af') or []]
    try:
        player.loaded()
        window.select_audio(2, remember=False)  # AC3 5.1, decoded
        player.wait(lambda: out_format(window) and not out_format(window).startswith('spdif'))
        feature.set_night('strong')
        player.wait(lambda: night() == ['luxacris-night'])
        # VERIFY: the dB levels parse (a bad graph fails and mpv disables it).
        assert 'threshold=-30dB' in night_filter('strong')
        assert player.query('ad-lavc-ac3drc') == 2 and player.query('audio-normalize-downmix') is True
        player.wait(lambda: out_format(window) and not out_format(window).startswith('spdif'))
        assert player.query('avsync') == pytest.approx(0, abs=0.1)
        # Passthrough on while playing: the receiver gets the untouched bitstream.
        window.set_passthrough('ac3', True)
        player.wait(lambda: out_format(window) == 'spdif-ac3')
        player.wait(lambda: night() == [])
        assert feature.night_value() == 'By your receiver (bitstreaming)'
        window.set_passthrough('ac3', False)
        player.wait(lambda: out_format(window) and not out_format(window).startswith('spdif'))
        player.wait(lambda: night() == ['luxacris-night'])
        feature.set_night('off')
        player.wait(lambda: night() == [])
        assert not player.errors, player.errors
    finally:
        player.close()


def test_a_night_filter_mpv_refuses_is_said_and_the_sound_plays_on(app, media, tmp_path, monkeypatch):
    """As in the YouTube player: a graph mpv cannot make, refused at the command; the row and the picture say it in
    the player's words, no error banner; the chain stays as it was and the file plays on with its sound."""
    from luxacris import local_audio
    player = Player(app, tmp_path, media['movie'])
    window = player.window
    feature = window.audio_extras
    try:
        player.loaded()
        player.wait(lambda: out_format(window) and not out_format(window).startswith('spdif'))
        monkeypatch.setitem(local_audio.NIGHT_GRAPHS, 'light', 'nosuchfilter=x=1')
        feature.set_night('light')
        player.wait(lambda: feature.night_value() == 'Not used · not taken')
        assert window.error_banner.isHidden() and [f.get('label') for f in player.query('af') or []] == []
        start = player.query('time-pos')
        player.wait(lambda: player.query('time-pos') > start + 0.5)
        assert player.query('current-ao') == 'null' and player.query('audio-params')
    finally:
        player.close()


def test_saved_night_mode_starts_in_the_filter_chain(app, media, tmp_path):
    saved = QSettings(str(tmp_path / 'local.ini'), QSettings.Format.IniFormat)
    for key, value in (('audio/night', 'light'), ('audio/silence', True), ('audio/wait_open', 0.5)):
        saved.setValue(key, value)
    saved.sync()
    player = Player(app, tmp_path, media['movie'])
    window = player.window
    try:
        player.loaded()
        assert [f.get('label') for f in player.query('af')] == ['luxacris-night']
        assert player.query('audio-stream-silence') is True and player.query('ad-lavc-ac3drc') == 1
        player.wait(lambda: out_format(window))
        assert not any(c[0] == 'af' for c in player.sent)  # no runtime re-add
        assert not player.errors, player.errors
    finally:
        player.close()


def test_keep_awake_and_per_file_delay_apply_live(app, media, tmp_path):
    player = Player(app, tmp_path, media['movie'])
    window = player.window
    feature = window.audio_extras
    try:
        player.loaded()
        player.wait(lambda: out_format(window))
        feature.set_receiver(silence=True, wait_open=0.5)
        assert player.query('audio-stream-silence') is True
        assert player.query('audio-wait-open') == pytest.approx(0.5)
        assert any(c == ('ao-reload',) for c in player.sent)
        player.wait(lambda: player.query('current-ao') == 'null')
        window.set_audio_delay(0.02)
        for _ in range(4):
            window.key_action(K.Key_Equal, M.ControlModifier)()
        # mpv's delay is the viewer's plus the wait for the screen (design 10.5), in whole ms.
        assert player.query('audio-delay') == pytest.approx(0.06 + window.screen_lag(), abs=5e-4)
        window.backend.command('seek', 3, 'absolute')
        player.wait(lambda: window.position > 2)
        # Another file plays with the device delay only; back here, the offset returns.
        window.open_path(media['ep01'])
        player.loaded(media['ep01'])
        assert player.query('audio-delay') == pytest.approx(0.02 + window.screen_lag(), abs=5e-4)
        window.open_path(media['movie'])
        player.loaded(media['movie'])
        assert player.query('audio-delay') == pytest.approx(0.06 + window.screen_lag(), abs=5e-4)
        assert window.file_audio_offset() == pytest.approx(0.04)
        assert not player.errors, player.errors
    finally:
        player.close()


def test_a_track_chosen_at_runtime_does_not_carry_into_the_next_file(app, media, tmp_path, monkeypatch):
    """mpv keeps a runtime `set aid N` as an option and reapplies it to a file it
    recognises (verified: the same file again; a copy of the EDL is not). A file
    with no library entry must pick by alang/default instead."""
    player = Player(app, tmp_path, media['movie'])
    window = player.window
    try:
        player.loaded()
        window.select_audio(2, remember=False)
        player.wait(lambda: player.query('aid') == 2)
        monkeypatch.setattr(window.library, 'entry', lambda path: None)  # e.g. the file changed size
        window.open_path(media['movie'], start=0)
        player.wait(lambda: window.loading or not window.loaded)
        player.loaded(media['movie'])
        assert player.query('aid') == 1 and window.current_audio_track()['id'] == 1
        assert not player.errors, player.errors
    finally:
        player.close()


@pytest.mark.parametrize('choice', ['night', 'delay'])
def test_the_next_entry_mpv_opens_itself_plays_the_sound_the_youtube_player_chose(server, tmp_path, monkeypatch,
                                                                                    choice):
    """A page's playlist, whose next entry mpv opens itself: Night mode and the delay the YouTube player changed
    meanwhile (the shared store) are what mpv holds for that entry, as the rows say. Muted, --ao=null (conftest)."""
    from PySide6.QtTest import QTest
    from conftest import styled_app
    from luxacris.local_app import LocalPlayerWindow
    from test_local_addresses_mpv import playing
    from test_local_ytdlp_mpv import player_with, stub
    path, _ = stub(tmp_path / 'stubs', 'playlist', f'{server.address}/v432/index.m3u8')
    monkeypatch.setenv('LUXACRIS_YT_DLP', str(path))
    arguments = LocalPlayerWindow.mpv_arguments
    monkeypatch.setattr(LocalPlayerWindow, 'mpv_arguments', lambda w: [*arguments(w), '--mute=yes'])
    monkeypatch.setattr(LocalPlayerWindow, 'screen_lag', lambda w: 0.0)     # the viewer's delay alone
    monkeypatch.setattr(LocalPlayerWindow, 'motion_lag', lambda w: 0.0)
    player = player_with(styled_app(), tmp_path)
    w = player.window
    try:
        w.mute.setChecked(True)
        w.backend.set('mute', True)
        if choice == 'night':
            w.audio_extras.set_night('light')
        assert w.open_stream(f'{server.address}/watch?list=pl')
        player.wait(lambda: playing(w, 'Entry 1'), 45)
        assert player.query('current-ao') == 'null' and player.query('mute') is True
        if choice == 'night':
            player.wait(lambda: [f.get('label') for f in player.query('af') or []] == ['luxacris-night'], 15)
            w.settings.setValue('audio/night', 'off')       # the YouTube player's pick
        else:
            w.set_audio_delay(0.1)
            player.wait(lambda: player.query('audio-delay') == pytest.approx(0.1), 10)
            w.settings.setValue('audio/delays', '{}')
        w.play_neighbor(1)
        player.wait(lambda: playing(w, 'Entry 2'), 45)
        QTest.qWait(1000)                                   # what entry 2 settles on
        if choice == 'night':
            assert w.audio_extras.night_value() == 'Off' and [f.get('label') for f in player.query('af') or []] == []
        else:
            assert w.audio_delay() == 0.0 and player.query('audio-delay') == pytest.approx(0.0)
    finally:
        player.close()