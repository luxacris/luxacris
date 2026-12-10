# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
import json

from PySide6.QtNetwork import QLocalSocket
from PySide6.QtWidgets import QApplication

from luxacris.backend import MpvBackend, playback_error


def test_a_note_hides_what_it_quotes_in_a_private_session():
    """A player line quoting mpv's or yt-dlp's words (an entry's failure, mpv's start error) keeps them out of the
    automatic log and the Playback log while a private session plays, as mpv's own lines are kept out; its own words
    stay."""
    from luxacris.player_log import PlaybackJournal
    QApplication.instance() or QApplication([])
    backend = MpvBackend()
    journaled, shown = [], []
    backend._journal = journaled.append
    backend.diagnostic.connect(shown.append)
    backend.privacy = PlaybackJournal('youtube')
    for private in (None, 'privVideo01'):
        backend.privacy.select(private)
        backend.note('Player: playlist entry not opened: {}', '[youtube] entryOne001: Incomplete data received')
    assert journaled == shown == ['Player: playlist entry not opened: [youtube] entryOne001: Incomplete data received',
                                  'Player: playlist entry not opened: <hidden>']


def test_bot_check_is_reported_instead_of_misleading_file_format_error():
    message = playback_error("[ytdl_hook] ERROR: Sign in to confirm you’re not a bot. "
                             "Use --cookies https://example.test/private?token=secret",
                             'unrecognized file format')
    assert 'sign-in/bot check' in message
    assert 'unrecognized file format' not in message
    assert 'secret' not in message
    assert 'cookies' not in message


def test_unrelated_failures_keep_the_actual_error():
    assert 'unsupported codec' in playback_error('Decoder failed', 'unsupported codec')
    assert 'bot check' not in playback_error('Decoder failed', 'unsupported codec')


class FakeSocket:
    def __init__(self):
        self.written = []

    def state(self):
        return QLocalSocket.LocalSocketState.ConnectedState

    def write(self, data):
        self.written.append(json.loads(data))


def connected_backend():
    QApplication.instance() or QApplication([])
    backend = MpvBackend()
    backend.socket = FakeSocket()
    events, errors, rejected = [], [], []
    backend.event.connect(events.append)
    backend.error.connect(errors.append)
    backend.command_error.connect(rejected.append)

    def feed(*messages):
        for message in messages:
            backend.lines.append(json.dumps(message).encode())
        while backend.lines:
            backend._dispatch()
    return backend, feed, events, errors, rejected


def test_events_of_a_replaced_file_do_not_mark_the_new_video_loaded_or_failed():
    backend, feed, events, errors, _ = connected_backend()
    first = backend.command('loadfile', 'A', 'replace', -1, {})
    feed({'request_id': first, 'error': 'success', 'data': {'playlist_entry_id': 1}},
         {'event': 'start-file', 'playlist_entry_id': 1})
    second = backend.command('loadfile', 'B', 'replace', -1, {})
    # A finished opening before mpv accepted B; its events arrive afterwards.
    feed({'event': 'file-loaded'},
         {'request_id': second, 'error': 'success', 'data': {'playlist_entry_id': 2}},
         {'event': 'end-file', 'reason': 'error', 'file_error': 'old', 'playlist_entry_id': 1},
         {'event': 'start-file', 'playlist_entry_id': 2})
    assert not [e for e in events if e.get('event') in ('file-loaded', 'end-file')]
    requested = [m['command'] for m in backend.socket.written]
    assert ['get_property', 'track-list'] not in requested  # no metadata fetch for A
    feed({'event': 'file-loaded'},
         {'event': 'end-file', 'reason': 'error', 'file_error': 'new', 'playlist_entry_id': 2})
    assert [e['event'] for e in events if e.get('event') in ('file-loaded', 'end-file')] == ['file-loaded', 'end-file']
    assert events[-1]['file_error'] == 'new'
    assert not errors


def test_a_replacement_publishes_its_own_track_list_first():
    backend, feed, events, _, _ = connected_backend()
    backend.web = False
    feed({'event': 'start-file'}, {'event': 'file-loaded'})
    old_list = backend.request_id
    delayed = backend.command('get_property', 'track-list')
    add = backend.command('sub-add', 'caption.srt', 'select')
    feed({'request_id': add}, {'event': 'start-file'})
    refresh = backend.request_id
    feed({'request_id': old_list, 'data': []}, {'event': 'file-loaded'})
    opening = backend.request_id
    feed({'request_id': refresh, 'data': []})
    assert not [e for e in events if e.get('name') == 'track-list']
    tracks = [{'type': 'audio', 'id': 2}]
    feed({'request_id': opening, 'data': tracks}, {'request_id': delayed, 'data': []})
    assert [e['data'] for e in events if e.get('name') == 'track-list'] == [tracks]


def test_rejected_command_is_not_a_fatal_player_error():
    backend, feed, _, errors, rejected = connected_backend()
    request = backend.command('seek', 5, 'relative')
    feed({'request_id': request, 'error': 'error running command'})
    assert rejected and 'seek' in rejected[0]
    assert not errors


def test_an_unavailable_frame_rate_estimate_is_no_playback_error():
    backend, feed, events, errors, rejected = connected_backend()
    request = backend.command('get_property', 'estimated-vf-fps')
    feed({'request_id': request, 'error': 'property unavailable'})
    assert rejected == [] and events[-1]['request_id'] == request
    other = backend.command('get_property', 'no-such-property')
    feed({'request_id': other, 'error': 'property not found'})
    assert rejected
